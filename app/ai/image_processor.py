"""Ephemeral in-memory image validation and EXIF stripping for AI permission verification.

Privacy & serverless guarantees:
- Processes uploaded images strictly in memory (zero writes to persistent disk or object storage).
- Validates actual magic bytes, Pillow integrity, dimensions, and decompression bomb limits.
- Strips EXIF, GPS, XMP, IPTC, and comment metadata before forwarding bytes to an AI provider.
- Explicitly wipes and releases the temporary byte buffer immediately upon exit (including errors).
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass

from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings
from app.core.exceptions import (
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
    ValidationAppError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_CHUNK_SIZE = 64 * 1024  # 64 KB

_MIME_TO_META: dict[str, tuple[str, str]] = {
    "image/jpeg": ("jpg", "JPEG"),
    "image/png": ("png", "PNG"),
    "image/webp": ("webp", "WEBP"),
}


class EphemeralImage:
    """Context-managed in-memory sanitized image buffer that zeroes memory on exit."""

    def __init__(
        self,
        *,
        content: bytes,
        mime_type: str,
        width: int,
        height: int,
    ) -> None:
        self._buffer: bytearray | None = bytearray(content)
        self.mime_type = mime_type
        self.width = width
        self.height = height
        self.file_size = len(content)
        self._released = False

    @property
    def is_released(self) -> bool:
        return self._released

    @property
    def data(self) -> bytes:
        if self._released or self._buffer is None:
            raise RuntimeError("Ephemeral image buffer has already been released.")
        return bytes(self._buffer)

    def release(self) -> None:
        """Zero out and release temporary image bytes immediately."""
        if self._buffer is not None:
            for idx in range(len(self._buffer)):
                self._buffer[idx] = 0
            self._buffer.clear()
            self._buffer = None
        self._released = True

    def __enter__(self) -> EphemeralImage:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


@dataclass(frozen=True, slots=True)
class _ProcessedImageResult:
    cleaned_bytes: bytes
    mime_type: str
    width: int
    height: int


def detect_image_mime_from_signature(raw_bytes: bytes) -> str | None:
    """Inspect magic bytes to detect supported image formats and reject non-images."""
    if len(raw_bytes) < 12:
        return None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def _decode_validate_and_strip_sync(
    raw_bytes: bytes,
    detected_mime: str,
    *,
    max_width: int,
    max_height: int,
    max_pixels: int,
) -> _ProcessedImageResult:
    """Verify image integrity, check dimensions, apply EXIF orientation, and strip all metadata."""
    _, pillow_format = _MIME_TO_META[detected_mime]
    previous_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()

        with Image.open(io.BytesIO(raw_bytes)) as img:
            actual_format = (img.format or "").upper()
            if actual_format != pillow_format:
                raise UnsupportedMediaTypeError()

            width, height = img.size
            if width <= 0 or height <= 0:
                raise UnsupportedMediaTypeError(message="Dimensi gambar tidak valid.")
            if width > max_width or height > max_height or (width * height) > max_pixels:
                raise ValidationAppError(
                    code="IMAGE_DIMENSIONS_EXCEEDED",
                    message=(
                        f"Dimensi gambar melebihi batas maksimum "
                        f"({max_width}x{max_height} piksel)."
                    ),
                )

            # Preserve upright orientation, then rebuild clean pixel container without EXIF/XMP/IPTC
            transposed = ImageOps.exif_transpose(img)
            t_width, t_height = transposed.size
            if t_width > max_width or t_height > max_height:
                raise ValidationAppError(
                    code="IMAGE_DIMENSIONS_EXCEEDED",
                    message=(
                        f"Dimensi gambar melebihi batas maksimum "
                        f"({max_width}x{max_height} piksel)."
                    ),
                )

            if pillow_format == "JPEG" and transposed.mode not in ("RGB", "L"):
                transposed = transposed.convert("RGB")
            elif pillow_format in ("PNG", "WEBP") and transposed.mode not in (
                "RGB",
                "RGBA",
                "L",
                "LA",
            ):
                transposed = transposed.convert("RGBA")

            clean_image = Image.new(transposed.mode, transposed.size)
            clean_image.putdata(list(transposed.getdata()))

            out = io.BytesIO()
            save_kwargs: dict[str, object] = {}
            if pillow_format == "JPEG":
                save_kwargs = {"quality": 85, "optimize": True}
            elif pillow_format == "WEBP":
                save_kwargs = {"quality": 85}
            elif pillow_format == "PNG":
                save_kwargs = {"optimize": True}

            clean_image.save(out, format=pillow_format, **save_kwargs)
            cleaned_bytes = out.getvalue()
            return _ProcessedImageResult(
                cleaned_bytes=cleaned_bytes,
                mime_type=detected_mime,
                width=t_width,
                height=t_height,
            )
    except (UnsupportedMediaTypeError, ValidationAppError):
        raise
    except Image.DecompressionBombError as exc:
        logger.warning("Rejected potential image decompression bomb.")
        raise ValidationAppError(
            code="IMAGE_DIMENSIONS_EXCEEDED",
            message="Resolusi gambar terlalu besar untuk diproses secara aman.",
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("Rejected invalid or corrupted image upload.")
        raise UnsupportedMediaTypeError(
            message="File gambar tidak valid, rusak, atau formatnya tidak didukung."
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max_pixels


class TemporaryImageProcessor:
    """Validates and sanitizes uploaded permission images strictly in memory."""

    def __init__(self, settings: Settings) -> None:
        self._max_upload_bytes = settings.effective_max_upload_bytes
        self._max_width = settings.max_image_width
        self._max_height = settings.max_image_height
        self._max_pixels = settings.max_image_pixels

    async def process_upload(self, upload: UploadFile) -> EphemeralImage:
        """Stream-read upload, enforce size/format/dimension checks, and strip metadata."""
        buffer = bytearray()
        try:
            while True:
                chunk = await upload.read(_CHUNK_SIZE)
                if not chunk:
                    break
                buffer.extend(chunk)
                if len(buffer) > self._max_upload_bytes:
                    max_mb = self._max_upload_bytes / (1024 * 1024)
                    raise PayloadTooLargeError(
                        message=f"Ukuran file melebihi batas maksimum {max_mb:.1f} MB."
                    )

            raw_bytes = bytes(buffer)
        finally:
            buffer.clear()

        if not raw_bytes:
            raise UnsupportedMediaTypeError(message="File gambar tidak boleh kosong.")

        detected_mime = detect_image_mime_from_signature(raw_bytes)
        if detected_mime is None:
            raise UnsupportedMediaTypeError()

        declared_mime = (upload.content_type or "").lower().strip()
        if declared_mime and declared_mime not in ("application/octet-stream", detected_mime):
            if not (declared_mime == "image/jpg" and detected_mime == "image/jpeg"):
                raise UnsupportedMediaTypeError(
                    message="Tipe MIME file tidak cocok dengan isi file gambar sebenarnya."
                )

        processed = await asyncio.to_thread(
            _decode_validate_and_strip_sync,
            raw_bytes,
            detected_mime,
            max_width=self._max_width,
            max_height=self._max_height,
            max_pixels=self._max_pixels,
        )

        if len(processed.cleaned_bytes) > self._max_upload_bytes:
            raise PayloadTooLargeError()

        return EphemeralImage(
            content=processed.cleaned_bytes,
            mime_type=processed.mime_type,
            width=processed.width,
            height=processed.height,
        )
