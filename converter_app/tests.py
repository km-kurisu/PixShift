import csv
import hashlib
import io
import tempfile
import zipfile
from pathlib import Path
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image


class ConversionEndpointTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.audit_path = Path(self.temp_dir.name) / "conversion_log.csv"
        self.settings_override = override_settings(AUDIT_LOG_PATH=self.audit_path)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(self.temp_dir.cleanup)

    @staticmethod
    def make_png(color: str) -> bytes:
        image = Image.new("RGB", (8, 8), color=color)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def test_batch_of_three_creates_verified_zip_and_audit_hashes(self):
        originals = [self.make_png(color) for color in ("red", "green", "blue")]
        uploads = [
            SimpleUploadedFile(f"sample-{index}.png", data, content_type="image/png")
            for index, data in enumerate(originals, start=1)
        ]

        response = self.client.post(
            "/api/convert/",
            {"target_format": "WEBP", "images": uploads},
        )

        self.assertEqual(response.status_code, 200)
        archive_bytes = b"".join(response.streaming_content)
        response.close()
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            converted_files = [name for name in archive.namelist() if name.endswith(".webp")]
            self.assertEqual(len(converted_files), 3)
            self.assertIn("conversion-report.csv", archive.namelist())
            for name in converted_files:
                with Image.open(io.BytesIO(archive.read(name))) as image:
                    self.assertEqual(image.format, "WEBP")
                    image.load()

            report = list(
                csv.DictReader(
                    io.StringIO(archive.read("conversion-report.csv").decode("utf-8"))
                )
            )

        self.assertEqual(len(report), 3)
        self.assertTrue(all(row["status"] == "success" for row in report))
        self.assertEqual(
            {row["source_sha256"] for row in report},
            {hashlib.sha256(data).hexdigest() for data in originals},
        )
        self.assertTrue(all(row["output_sha256"] for row in report))
        with self.audit_path.open(encoding="utf-8", newline="") as audit_file:
            audit_rows = list(csv.DictReader(audit_file))
        self.assertEqual(len(audit_rows), 3)

    def test_single_file_downloads_as_image_not_zip(self):
        source = self.make_png("purple")
        job_id = str(uuid4())
        response = self.client.post(
            "/api/convert/",
            {
                "target_format": "WEBP",
                "images": SimpleUploadedFile(
                    "single.png", source, content_type="image/png"
                ),
            },
            HTTP_X_CONVERSION_JOB=job_id,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Output-Filename"], "single-converted.webp")
        self.assertIn("single-converted.webp", response["Content-Disposition"])
        self.assertNotEqual(response["Content-Type"], "application/zip")
        image_bytes = b"".join(response.streaming_content)
        response.close()
        with Image.open(io.BytesIO(image_bytes)) as converted:
            self.assertEqual(converted.format, "WEBP")
            converted.load()
        progress = self.client.get(f"/api/progress/{job_id}/").json()
        self.assertEqual(progress["status"], "complete")
        self.assertEqual(progress["files"][0]["status"], "success")

    def test_corrupt_image_is_reported_and_logged(self):
        job_id = str(uuid4())
        response = self.client.post(
            "/api/convert/",
            {
                "target_format": "PNG",
                "images": SimpleUploadedFile(
                    "broken.png", b"not an image", content_type="image/png"
                ),
            },
            HTTP_X_CONVERSION_JOB=job_id,
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["results"][0]["status"], "failed")
        progress = self.client.get(f"/api/progress/{job_id}/").json()
        self.assertEqual(progress["status"], "complete")
        self.assertEqual(progress["files"][0]["status"], "failed")
        with self.audit_path.open(encoding="utf-8", newline="") as audit_file:
            audit_rows = list(csv.DictReader(audit_file))
        self.assertEqual(len(audit_rows), 1)
        self.assertEqual(audit_rows[0]["status"], "failed")

    @override_settings(MAX_CONVERSIONS_PER_MINUTE=0)
    def test_anonymous_conversion_requests_are_rate_limited(self):
        response = self.client.post(
            "/api/convert/",
            {
                "target_format": "PNG",
                "images": SimpleUploadedFile(
                    "limited.png", self.make_png("red"), content_type="image/png"
                ),
            },
        )

        self.assertEqual(response.status_code, 429)
        self.assertIn("request limit", response.json()["error"])
        self.assertFalse(self.audit_path.exists())

    def test_all_supported_output_formats_are_decodable(self):
        source = self.make_png("gold")
        for target_format in ("JPEG", "PNG", "WEBP", "TIFF", "BMP"):
            with self.subTest(target_format=target_format):
                upload = SimpleUploadedFile(
                    "format-test.png", source, content_type="image/png"
                )
                response = self.client.post(
                    "/api/convert/",
                    {
                        "target_format": target_format,
                        "images": [
                            upload,
                            SimpleUploadedFile(
                                "format-test-2.png", source, content_type="image/png"
                            ),
                            SimpleUploadedFile(
                                "format-test-3.png", source, content_type="image/png"
                            ),
                        ],
                    },
                )
                self.assertEqual(response.status_code, 200)
                archive_bytes = b"".join(response.streaming_content)
                response.close()
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                    output_name = next(
                        name
                        for name in archive.namelist()
                        if name != "conversion-report.csv"
                    )
                    output_bytes = archive.read(output_name)
                    with Image.open(io.BytesIO(output_bytes)) as converted:
                        expected_format = "JPEG" if target_format == "JPEG" else target_format
                        self.assertEqual(converted.format, expected_format)
                        converted.load()
                    report = list(
                        csv.DictReader(
                            io.StringIO(
                                archive.read("conversion-report.csv").decode("utf-8")
                            )
                        )
                    )
                self.assertEqual(len(report), 3)
                self.assertTrue(all(row["status"] == "success" for row in report))
                if target_format == "PNG":
                    self.assertEqual(
                        report[0]["source_sha256"],
                        report[0]["output_sha256"],
                    )

    def test_jpeg_conversion_reports_loss_and_composites_transparency(self):
        image = Image.new("RGBA", (8, 8), (255, 0, 0, 0))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        response = self.client.post(
            "/api/convert/",
            {
                "target_format": "JPEG",
                "images": SimpleUploadedFile(
                    "transparent.png", buffer.getvalue(), content_type="image/png"
                ),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Output-Filename"], "transparent-converted.jpg")
        image_bytes = b"".join(response.streaming_content)
        response.close()
        with Image.open(io.BytesIO(image_bytes)) as converted:
            self.assertEqual(converted.mode, "RGB")
            self.assertEqual(converted.getpixel((0, 0)), (255, 255, 255))
        with self.audit_path.open(encoding="utf-8", newline="") as audit_file:
            report = list(csv.DictReader(audit_file))
        self.assertIn("lossy", report[0]["message"])
        self.assertIn("white", report[0]["message"])
