import hashlib
import shutil
import warnings
from pathlib import Path

from PIL import Image, UnidentifiedImageError


SUPPORTED_INPUT_FORMATS = {"BMP", "JPEG", "PNG", "TIFF", "WEBP"}
OUTPUT_EXTENSIONS = {
    "BMP": "bmp",
    "JPEG": "jpg",
    "PNG": "png",
    "TIFF": "tiff",
    "WEBP": "webp",
}
MAX_IMAGE_PIXELS = 40_000_000


class ConversionError(Exception):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def convert_image(
    source_path: Path,
    output_path: Path,
    target_format: str,
    source_sha256: str,
) -> dict[str, str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source_path) as probe:
                source_format = probe.format
                frame_count = getattr(probe, "n_frames", 1)
                dimensions = probe.size

            if source_format not in SUPPORTED_INPUT_FORMATS:
                raise ConversionError("The file is not a supported image format.")
            if frame_count > 1:
                raise ConversionError(
                    "Animated or multi-page images are not supported; no frames were discarded."
                )
            if dimensions[0] * dimensions[1] > MAX_IMAGE_PIXELS:
                raise ConversionError("Image exceeds the 40-megapixel processing limit.")

            with Image.open(source_path) as image:
                image.load()
                original_info = image.info
                image_to_save = image
                message = ""
                has_alpha = (
                    "A" in image_to_save.getbands()
                    or image_to_save.mode == "P"
                    and "transparency" in original_info
                )

                if source_format == target_format:
                    shutil.copyfile(source_path, output_path)
                    message = "Already in the selected format; copied without re-encoding."
                elif target_format == "JPEG":
                    if has_alpha:
                        rgba = image_to_save.convert("RGBA")
                        background = Image.new("RGB", rgba.size, "white")
                        background.paste(rgba, mask=rgba.getchannel("A"))
                        image_to_save = background
                        message = "Transparency was composited onto white for JPEG."
                    elif image_to_save.mode not in {"RGB", "L"}:
                        image_to_save = image_to_save.convert("RGB")
                    message = (message + " " if message else "") + (
                        "JPEG uses lossy encoding (quality 95)."
                    )
                elif target_format == "WEBP" and image_to_save.mode not in {
                    "RGB",
                    "RGBA",
                    "L",
                }:
                    image_to_save = image_to_save.convert("RGBA" if has_alpha else "RGB")
                elif target_format == "PNG" and image_to_save.mode in {
                    "CMYK",
                    "YCbCr",
                    "LAB",
                    "HSV",
                    "F",
                }:
                    image_to_save = image_to_save.convert("RGB")
                elif target_format == "BMP" and image_to_save.mode not in {
                    "1",
                    "L",
                    "P",
                    "RGB",
                    "RGBA",
                }:
                    image_to_save = image_to_save.convert("RGB")

                if source_format != target_format:
                    save_options: dict[str, object] = {}
                    icc_profile = original_info.get("icc_profile")
                    exif = original_info.get("exif")
                    if icc_profile:
                        save_options["icc_profile"] = icc_profile
                    if exif:
                        save_options["exif"] = exif

                    if target_format == "JPEG":
                        save_options.update(quality=95, subsampling=0, optimize=True)
                    elif target_format == "PNG":
                        save_options["optimize"] = True
                    elif target_format == "TIFF":
                        save_options["compression"] = "tiff_lzw"
                    elif target_format == "WEBP":
                        save_options.update(lossless=True, method=4)

                    image_to_save.save(
                        output_path,
                        format=target_format,
                        **save_options,
                    )

            with Image.open(output_path) as converted:
                converted.load()
                if converted.format != target_format:
                    raise ConversionError("The output format did not match the selected format.")

        if sha256_file(source_path) != source_sha256:
            raise ConversionError("The source file changed during conversion.")

        return {
            "status": "success",
            "source_sha256": source_sha256,
            "output_sha256": sha256_file(output_path),
            "source_format": source_format,
            "message": message.strip(),
        }
    except ConversionError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as error:
        raise ConversionError(f"Image could not be safely converted: {error}") from error
