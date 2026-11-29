"""Pillow image validation, magic-byte inspection, bounded upload reading, EXIF normalization & compression."""

import io
from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError, features

from app.core.exceptions import ValidationError

_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _detect_image_magic(raw_bytes: bytes) -> str:
    """Inspect leading file signature / magic bytes and return 'JPEG', 'PNG', or 'WEBP'."""
    if raw_bytes.startswith(_JPEG_MAGIC):
        return "JPEG"
    if raw_bytes.startswith(_PNG_MAGIC):
        return "PNG"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "WEBP"
    raise ValidationError(
        "Only valid JPEG, PNG, and WebP images are allowed.",
        code="UNSUPPORTED_IMAGE_FORMAT",
    )


async def read_upload_bytes_limited(
    upload: UploadFile,
    *,
    max_bytes: int,
    chunk_size: int = 64 * 1024,
) -> bytes:
    """Read an uploaded file incrementally while counting actual bytes to enforce max_bytes."""
    total = 0
    buf = bytearray()
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            limit_mb = max_bytes // (1024 * 1024) or 1
            raise ValidationError(
                f"Photo size must not exceed {limit_mb} MB.",
                code="PHOTO_TOO_LARGE",
            )
        buf.extend(chunk)
    return bytes(buf)


def validate_and_compress_image(
    raw_bytes: bytes,
    *,
    max_bytes: int,
    max_dimension: int = 1280,
) -> tuple[bytes, str, str]:
    """Validate uploaded bytes (size + magic bytes + Pillow decode) and compress to WebP or JPEG."""
    if not raw_bytes:
        raise ValidationError("Please attach a photo as supporting evidence.", code="PHOTO_REQUIRED")

    if len(raw_bytes) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024) or 1
        raise ValidationError(
            f"Photo size must not exceed {limit_mb} MB.",
            code="PHOTO_TOO_LARGE",
        )

    expected_format = _detect_image_magic(raw_bytes)

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in _ALLOWED_FORMATS or fmt != expected_format:
                raise ValidationError(
                    "Only valid JPEG, PNG, and WebP images are allowed.",
                    code="UNSUPPORTED_IMAGE_FORMAT",
                )
            probe.verify()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError(
            "Uploaded file is not a valid image.",
            code="INVALID_IMAGE",
        ) from exc

    # Re-open fresh stream after verify() exhausted the decoder and decode full pixels
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)
            if max(img.size) > max_dimension:
                img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

            out = io.BytesIO()
            use_webp = features.check("webp")
            if use_webp:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                img.save(out, format="WEBP", quality=82, method=4)
                return out.getvalue(), "image/webp", ".webp"

            if img.mode != "RGB":
                img = img.convert("RGB")
            img.save(out, format="JPEG", quality=84, optimize=True)
            return out.getvalue(), "image/jpeg", ".jpg"
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError(
            "Uploaded file is not a valid image.",
            code="INVALID_IMAGE",
        ) from exc
