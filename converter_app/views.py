import csv
import hashlib
import io
import logging
import re
import shutil
import tempfile
import threading
import time
import zipfile
from collections import deque
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path, PurePosixPath
from typing import Generator
from uuid import UUID

from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobClient
from django.conf import settings
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from .image_conversion import (
    ConversionError,
    OUTPUT_EXTENSIONS,
    convert_image,
)


logger = logging.getLogger(__name__)
AUDIT_FIELDS = (
    "timestamp_utc",
    "original_filename",
    "output_filename",
    "source_format",
    "output_format",
    "source_sha256",
    "output_sha256",
    "status",
    "message",
)
_audit_lock = threading.Lock()
_progress_lock = threading.Lock()
_conversion_rate_lock = threading.Lock()
_conversion_slot = threading.BoundedSemaphore(1)
_progress_jobs: dict[str, dict] = {}
_conversion_timestamps: deque[float] = deque()


class TemporaryDownloadResponse(FileResponse):
    def __init__(self, path: Path, *args, **kwargs):
        self._temporary_path = path
        super().__init__(path.open("rb"), *args, **kwargs)

    def close(self):
        super().close()
        self._temporary_path.unlink(missing_ok=True)


@ensure_csrf_cookie
def index(request: HttpRequest) -> HttpResponse:
    frontend_index = Path(settings.BASE_DIR) / "frontend" / "dist" / "index.html"
    if not frontend_index.is_file():
        return HttpResponse(
            "The frontend has not been built. Run start.bat from the project folder.",
            status=503,
            content_type="text/plain",
        )
    return render(request, "index.html")


@ensure_csrf_cookie
@require_GET
def csrf_cookie(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"ready": True})


def _safe_filename(upload_name: str, used_names: set[str], extension: str) -> str:
    basename = PurePosixPath(upload_name.replace("\\", "/")).name
    stem = Path(basename).stem
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "image"
    candidate = f"{safe_stem}-converted.{extension}"
    unique_candidate = candidate
    suffix = 2
    while unique_candidate.casefold() in used_names:
        unique_candidate = f"{safe_stem}-converted-{suffix}.{extension}"
        suffix += 1
    used_names.add(unique_candidate.casefold())
    return unique_candidate


def _csv_safe(value: str) -> str:
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@contextmanager
def _audit_blob_client() -> Generator[BlobClient, None, None]:
    credential = DefaultAzureCredential(
        managed_identity_client_id=settings.AZURE_CLIENT_ID
    )
    blob = None
    try:
        blob = BlobClient.from_blob_url(
            settings.AUDIT_BLOB_URL,
            credential=credential,
        )
        yield blob
    finally:
        try:
            if blob is not None:
                blob.close()
        finally:
            credential.close()


def _append_audit_rows(rows: list[dict[str, str]]) -> bool:
    with _audit_lock:
        if settings.AUDIT_BLOB_URL:
            try:
                with _audit_blob_client() as blob:
                    try:
                        blob.create_append_blob()
                    except ResourceExistsError:
                        pass

                    if blob.get_blob_properties().size == 0:
                        blob.append_block(_report_csv([]).encode("utf-8"))
                    if rows:
                        buffer = io.StringIO(newline="")
                        csv.DictWriter(buffer, fieldnames=AUDIT_FIELDS).writerows(rows)
                        blob.append_block(buffer.getvalue().encode("utf-8"))
                return True
            except AzureError as error:
                logger.error(
                    "Azure Blob audit write failed (%s, HTTP status %s, service error %s).",
                    type(error).__name__,
                    getattr(error, "status_code", "n/a"),
                    getattr(error, "error_code", "n/a"),
                )
                return False

        log_path = Path(settings.AUDIT_LOG_PATH)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not log_path.exists() or log_path.stat().st_size == 0
        with log_path.open("a", encoding="utf-8", newline="") as audit_file:
            writer = csv.DictWriter(audit_file, fieldnames=AUDIT_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerows(rows)
        return True


def _single_active_conversion(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _conversion_slot.acquire(blocking=False):
            return JsonResponse(
                {"error": "Another batch is being converted. Please try again shortly."},
                status=429,
            )
        try:
            now = time.monotonic()
            with _conversion_rate_lock:
                while (
                    _conversion_timestamps
                    and now - _conversion_timestamps[0] >= 60
                ):
                    _conversion_timestamps.popleft()
                if len(_conversion_timestamps) >= settings.MAX_CONVERSIONS_PER_MINUTE:
                    return JsonResponse(
                        {"error": "Conversion request limit reached. Try again in a minute."},
                        status=429,
                    )
                _conversion_timestamps.append(now)
            return view(request, *args, **kwargs)
        finally:
            _conversion_slot.release()

    return wrapped


def _failed_result(
    original_filename: str,
    output_filename: str,
    target_format: str,
    message: str,
    source_sha256: str = "",
    source_format: str = "",
) -> dict[str, str]:
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "original_filename": _csv_safe(original_filename),
        "output_filename": output_filename,
        "source_format": source_format,
        "output_format": target_format,
        "source_sha256": source_sha256,
        "output_sha256": "",
        "status": "failed",
        "message": _csv_safe(message),
    }


def _stage_upload(upload, destination: Path) -> str:
    digest = hashlib.sha256()
    with destination.open("wb") as staged:
        for chunk in upload.chunks():
            staged.write(chunk)
            digest.update(chunk)
    return digest.hexdigest()


def _create_progress_job(job_id: str | None, uploads) -> None:
    if job_id is None:
        return
    with _progress_lock:
        now = datetime.now(timezone.utc).timestamp()
        expired = [
            existing_id
            for existing_id, job in _progress_jobs.items()
            if now - job["created_at"] > 1800
        ]
        for existing_id in expired:
            del _progress_jobs[existing_id]
        _progress_jobs[job_id] = {
            "created_at": now,
            "status": "running",
            "files": [
                {"filename": upload.name, "status": "queued", "message": ""}
                for upload in uploads
            ],
        }


def _update_progress(
    job_id: str | None, index: int, status: str, message: str = ""
) -> None:
    if job_id is None:
        return
    with _progress_lock:
        job = _progress_jobs.get(job_id)
        if job is not None and 0 <= index < len(job["files"]):
            job["files"][index].update(status=status, message=message)


def _finish_progress_job(job_id: str | None) -> None:
    if job_id is None:
        return
    with _progress_lock:
        job = _progress_jobs.get(job_id)
        if job is not None:
            job["status"] = "complete"


def _convert_staged_file(
    source_path: Path,
    output_path: Path,
    target_format: str,
    source_sha256: str,
    job_id: str | None = None,
    index: int = 0,
) -> dict[str, str]:
    _update_progress(job_id, index, "processing")
    try:
        result = convert_image(source_path, output_path, target_format, source_sha256)
        _update_progress(job_id, index, "success", result["message"])
        return result
    except ConversionError as error:
        _update_progress(job_id, index, "failed", str(error))
        raise


@require_GET
def conversion_progress(request: HttpRequest, job_id: UUID) -> JsonResponse:
    with _progress_lock:
        job = _progress_jobs.get(str(job_id))
        if job is None:
            return JsonResponse({"error": "Conversion progress was not found."}, status=404)
        return JsonResponse(
            {
                "status": job["status"],
                "files": job["files"],
            }
        )


def _report_csv(results: list[dict[str, str]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=AUDIT_FIELDS)
    writer.writeheader()
    writer.writerows(results)
    return buffer.getvalue()


@require_POST
@_single_active_conversion
def convert_batch(request: HttpRequest) -> HttpResponse:
    target_format = request.POST.get("target_format", "").upper()
    if target_format == "JPG":
        target_format = "JPEG"
    if target_format not in OUTPUT_EXTENSIONS:
        return JsonResponse({"error": "Choose a supported output format."}, status=400)

    uploads = request.FILES.getlist("images")
    if not uploads:
        return JsonResponse({"error": "Select at least one image."}, status=400)
    if len(uploads) > settings.MAX_BATCH_FILES:
        return JsonResponse(
            {"error": f"A batch can contain at most {settings.MAX_BATCH_FILES} images."},
            status=400,
        )
    if sum(upload.size for upload in uploads) > settings.MAX_BATCH_SIZE_BYTES:
        return JsonResponse(
            {
                "error": (
                    "A batch cannot exceed the "
                    f"{settings.MAX_BATCH_SIZE_BYTES // (1024 * 1024)} MiB "
                    "total upload limit."
                )
            },
            status=400,
        )

    try:
        job_id = str(UUID(request.headers.get("X-Conversion-Job", "")))
    except ValueError:
        job_id = None
    _create_progress_job(job_id, uploads)

    extension = OUTPUT_EXTENSIONS[target_format]
    results: list[dict[str, str]] = []
    completed_paths: list[tuple[Path, str]] = []
    used_names: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="pixshift-") as working_dir:
        working_path = Path(working_dir)
        staged_jobs = []
        for index, upload in enumerate(uploads, start=1):
            output_name = _safe_filename(upload.name, used_names, extension)
            if upload.size > settings.MAX_IMAGE_SIZE_BYTES:
                max_image_mib = settings.MAX_IMAGE_SIZE_BYTES // (1024 * 1024)
                _update_progress(
                    job_id,
                    index - 1,
                    "failed",
                    f"File exceeds the {max_image_mib} MiB per-image limit.",
                )
                results.append(
                    _failed_result(
                        upload.name,
                        output_name,
                        target_format,
                        f"File exceeds the {max_image_mib} MiB per-image limit.",
                    )
                )
                continue

            source_path = working_path / f"source-{index}"
            try:
                source_hash = _stage_upload(upload, source_path)
            except OSError as error:
                _update_progress(
                    job_id,
                    index - 1,
                    "failed",
                    f"Could not stage uploaded file: {error}",
                )
                results.append(
                    _failed_result(
                        upload.name,
                        output_name,
                        target_format,
                        f"Could not stage uploaded file: {error}",
                    )
                )
                continue

            output_path = working_path / output_name
            staged_jobs.append(
                (index, upload.name, output_name, source_path, output_path, source_hash)
            )

        worker_count = min(2, len(staged_jobs))
        if worker_count:
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                futures = {
                    index: executor.submit(
                        _convert_staged_file,
                        source_path,
                        output_path,
                        target_format,
                        source_hash,
                        job_id,
                        index - 1,
                    )
                    for index, _, _, source_path, output_path, source_hash in staged_jobs
                }
                for index, original_name, output_name, source_path, output_path, source_hash in staged_jobs:
                    try:
                        conversion = futures[index].result()
                        result = {
                            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                            "original_filename": _csv_safe(original_name),
                            "output_filename": output_name,
                            "source_format": conversion["source_format"],
                            "output_format": target_format,
                            "source_sha256": conversion["source_sha256"],
                            "output_sha256": conversion["output_sha256"],
                            "status": conversion["status"],
                            "message": _csv_safe(conversion["message"]),
                        }
                        results.append(result)
                        completed_paths.append((output_path, output_name))
                    except ConversionError as error:
                        results.append(
                            _failed_result(
                                original_name,
                                output_name,
                                target_format,
                                str(error),
                                source_hash,
                            )
                        )

        results.sort(key=lambda result: result["timestamp_utc"])
        audit_saved = _append_audit_rows(results)
        audit_status = "saved" if audit_saved else "unavailable"
        if settings.VERCEL_RUNTIME and not settings.AUDIT_BLOB_URL:
            audit_status = "temporary" if audit_saved else "unavailable"
            audit_warning = (
                "Audit logs are stored only on temporary Vercel function storage "
                "and are not durable. Configure Azure Blob Storage for persistent logs."
                if audit_saved
                else "Audit log could not be written to temporary Vercel storage."
            )
        elif not audit_saved:
            audit_warning = (
                "Audit logging could not be confirmed. Check audit storage access "
                "before relying on audit completeness."
            )
        else:
            audit_warning = ""
        successful = [item for item in results if item["status"] == "success"]
        _finish_progress_job(job_id)
        if not successful:
            response_body = {
                "error": "No images could be converted.",
                "results": results,
            }
            if audit_warning:
                response_body["audit_warning"] = audit_warning
            return JsonResponse(response_body, status=422)

        if len(uploads) == 1:
            output_path, output_name = completed_paths[0]
            download_file = tempfile.NamedTemporaryFile(
                prefix="converted-image-", suffix=f".{extension}", delete=False
            )
            download_path = Path(download_file.name)
            download_file.close()
            try:
                shutil.copyfile(output_path, download_path)
            except OSError:
                download_path.unlink(missing_ok=True)
                raise

            response = TemporaryDownloadResponse(
                download_path,
                as_attachment=True,
                filename=output_name,
            )
            response["X-Converted-Count"] = "1"
            response["X-Failed-Count"] = "0"
            response["X-Output-Filename"] = output_name
            response["X-Audit-Status"] = audit_status
            return response

        archive_file = tempfile.NamedTemporaryFile(
            prefix="converted-images-", suffix=".zip", delete=False
        )
        archive_path = Path(archive_file.name)
        archive_file.close()
        try:
            with zipfile.ZipFile(
                archive_path, mode="w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for output_path, output_name in completed_paths:
                    archive.write(output_path, arcname=output_name)
                archive.writestr("conversion-report.csv", _report_csv(results))
        except (OSError, zipfile.BadZipFile):
            archive_path.unlink(missing_ok=True)
            raise

    response = TemporaryDownloadResponse(
        archive_path,
        as_attachment=True,
        filename="converted-images.zip",
        content_type="application/zip",
    )
    response["X-Converted-Count"] = str(len(successful))
    response["X-Failed-Count"] = str(len(results) - len(successful))
    response["X-Audit-Status"] = audit_status
    return response


@require_GET
def download_audit_log(request: HttpRequest) -> HttpResponse:
    if settings.AUDIT_BLOB_URL:
        try:
            with _audit_blob_client() as blob:
                audit_content = blob.download_blob().readall()
        except ResourceNotFoundError:
            return JsonResponse(
                {"error": "No conversions have been logged yet."}, status=404
            )
        except AzureError as error:
            logger.error(
                "Azure Blob audit download failed (%s, HTTP status %s, service error %s).",
                type(error).__name__,
                getattr(error, "status_code", "n/a"),
                getattr(error, "error_code", "n/a"),
            )
            return JsonResponse(
                {"error": "The audit log is temporarily unavailable. Try again later."},
                status=503,
            )
        return HttpResponse(
            audit_content,
            content_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="conversion_log.csv"'},
        )

    log_path = Path(settings.AUDIT_LOG_PATH)
    if not log_path.is_file():
        return JsonResponse({"error": "No conversions have been logged yet."}, status=404)
    return FileResponse(
        log_path.open("rb"),
        as_attachment=True,
        filename="conversion_log.csv",
        content_type="text/csv",
    )
