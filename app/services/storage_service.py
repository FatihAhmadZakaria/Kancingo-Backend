"""Private evidence photo validation, EXIF stripping, secure storage, and retention cleanup."""

from __future__ import annotations

import asyncio
import io
import os
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    NotFoundError,
    PayloadTooLargeError,
    StorageError,
    UnsupportedMediaTypeError,
)
from app.core.logging import get_logger
from app.core.security import sanitize_display_filename
from app.database.base import utc_now
from app.repositories.evidence_repository import EvidenceRepository

logger = get_logger(__name__)

# Guard against decompression bombs while supporting modern smartphone photos
Image.MAX_IMAGE_PIXELS = 25_000_000

_STORAGE_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")

_MIME_TO_META: dict[str, tuple[str, str]] = {
    "image/jpeg": ("jpg", "JPEG"),
    "image/png": ("png", "PNG"),
    "image/webp": ("webp", "WEBP"),
}

_FORMAT_TO_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

_CHUNK_SIZE = 64 * 1024  # 64 KB


@dataclass(frozen=True, slots=True)
class ProcessedEvidence:
    """Validated, EXIF-stripped evidence payload ready for private storage and AI evaluation."""

    content: bytes
    mime_type: str
    extension: str
    file_size: int
    original_filename: str


@dataclass(frozen=True, slots=True)
class StoredEvidenceFile:
    """Metadata returned after persisting an evidence image to private storage."""

    storage_filename: str
    original_filename: str
    mime_type: str
    file_size: int
    sanitized_bytes: bytes


def detect_image_mime_from_signature(raw_bytes: bytes) -> str | None:
    """Inspect magic bytes to detect supported image types and reject executables/other files."""
    if len(raw_bytes) < 12:
        return None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def _decode_and_strip_exif_sync(raw_bytes: bytes, detected_mime: str) -> tuple[bytes, str, str]:
    """Decode image via Pillow, apply EXIF orientation, and re-encode without EXIF metadata."""
    extension, pillow_format = _MIME_TO_META[detected_mime]
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()

        with Image.open(io.BytesIO(raw_bytes)) as img:
            actual_format = (img.format or "").upper()
            if actual_format != pillow_format:
                raise UnsupportedMediaTypeError()

            # Apply orientation before stripping EXIF so rotated phone photos remain upright
            transposed = ImageOps.exif_transpose(img)
            if pillow_format == "JPEG" and transposed.mode not in ("RGB", "L"):
                transposed = transposed.convert("RGB")
            elif pillow_format in ("PNG", "WEBP") and transposed.mode not in (
                "RGB",
                "RGBA",
                "L",
                "LA",
            ):
                transposed = transposed.convert("RGBA")

            # Rebuild clean image container so EXIF/XMP/IPTC/comment metadata are not carried over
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
    except UnsupportedMediaTypeError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        logger.warning("Rejected invalid or corrupted image upload.")
        raise UnsupportedMediaTypeError(
            message="File gambar tidak valid, rusak, atau formatnya tidak didukung."
        ) from exc

    return cleaned_bytes, detected_mime, extension


class StorageService:
    """Manages private local VPS storage for evidence images."""

    def __init__(self, settings: Settings) -> None:
        self._base_dir = settings.storage_path.resolve()
        self._max_upload_size = settings.max_upload_size
        self._retention_days = settings.evidence_retention_days

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def ensure_storage_dir(self) -> None:
        """Create private evidence directory with restricted permissions if missing."""
        self._base_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._base_dir, 0o700)
        except OSError:
            # Windows/mounted volumes may ignore POSIX chmod
            pass

    async def validate_and_prepare_upload(self, upload: UploadFile) -> ProcessedEvidence:
        """Stream-read upload with strict size cap, verify signature, and strip EXIF metadata."""
        buffer = bytearray()
        while True:
            chunk = await upload.read(_CHUNK_SIZE)
            if not chunk:
                break
            buffer.extend(chunk)
            if len(buffer) > self._max_upload_size:
                raise PayloadTooLargeError(
                    message=(
                        f"Ukuran file melebihi batas maksimum "
                        f"{self._max_upload_size // (1024 * 1024)} MB."
                    )
                )

        raw_bytes = bytes(buffer)
        if not raw_bytes:
            raise UnsupportedMediaTypeError(message="File bukti tidak boleh kosong.")

        detected_mime = detect_image_mime_from_signature(raw_bytes)
        if detected_mime is None:
            raise UnsupportedMediaTypeError()

        declared_mime = (upload.content_type or "").lower().strip()
        if declared_mime and declared_mime not in ("application/octet-stream", detected_mime):
            # Allow common image/jpg alias for JPEG
            if not (declared_mime == "image/jpg" and detected_mime == "image/jpeg"):
                raise UnsupportedMediaTypeError(
                    message="Tipe MIME file tidak cocok dengan isi file gambar sebenarnya."
                )

        cleaned_bytes, mime_type, extension = await asyncio.to_thread(
            _decode_and_strip_exif_sync, raw_bytes, detected_mime
        )

        if len(cleaned_bytes) > self._max_upload_size:
            raise PayloadTooLargeError()

        return ProcessedEvidence(
            content=cleaned_bytes,
            mime_type=mime_type,
            extension=extension,
            file_size=len(cleaned_bytes),
            original_filename=sanitize_display_filename(upload.filename),
        )

    def _resolve_safe_path(self, storage_filename: str) -> Path:
        """Resolve a validated UUID filename strictly inside the private storage directory."""
        if not _STORAGE_FILENAME_RE.match(storage_filename):
            raise NotFoundError(code="EVIDENCE_NOT_FOUND", message="File bukti tidak ditemukan.")

        candidate = (self._base_dir / storage_filename).resolve()
        if candidate.parent != self._base_dir:
            raise NotFoundError(code="EVIDENCE_NOT_FOUND", message="File bukti tidak ditemukan.")
        return candidate

    def _write_atomic_sync(self, target_path: Path, data: bytes) -> None:
        self.ensure_storage_dir()
        tmp_path = self._base_dir / f".tmp-{uuid.uuid4().hex}"
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target_path)
            try:
                os.chmod(target_path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise StorageError() from exc

    async def save_processed_evidence(self, processed: ProcessedEvidence) -> StoredEvidenceFile:
        """Persist validated, EXIF-stripped evidence under a random UUID filename."""
        storage_filename = f"{uuid.uuid4().hex}.{processed.extension}"
        target_path = self._resolve_safe_path(storage_filename)
        await asyncio.to_thread(self._write_atomic_sync, target_path, processed.content)

        return StoredEvidenceFile(
            storage_filename=storage_filename,
            original_filename=processed.original_filename,
            mime_type=processed.mime_type,
            file_size=processed.file_size,
            sanitized_bytes=processed.content,
        )

    def get_existing_file_path(self, storage_filename: str) -> Path:
        """Return safe filesystem path to an existing evidence file, or raise NotFoundError."""
        path = self._resolve_safe_path(storage_filename)
        if not path.is_file():
            raise NotFoundError(code="EVIDENCE_NOT_FOUND", message="File bukti tidak tersedia.")
        return path

    def _delete_file_sync(self, storage_filename: str) -> bool:
        try:
            path = self._resolve_safe_path(storage_filename)
        except NotFoundError:
            return False
        if not path.exists():
            return False
        try:
            path.unlink()
            return True
        except OSError:
            logger.error("Failed to remove evidence file from private storage.", exc_info=True)
            return False

    async def delete_file(self, storage_filename: str) -> bool:
        """Safely remove an evidence file from private storage."""
        return await asyncio.to_thread(self._delete_file_sync, storage_filename)

    async def purge_expired_evidence(
        self,
        session: AsyncSession,
        *,
        retention_days: int | None = None,
        batch_size: int = 200,
    ) -> int:
        """Delete expired evidence photos from both private disk and PostgreSQL metadata."""
        days = retention_days if retention_days is not None else self._retention_days
        cutoff = utc_now() - timedelta(days=days)
        repo = EvidenceRepository(session)

        expired_rows = await repo.list_expired(cutoff=cutoff, limit=batch_size)
        removed_count = 0
        for row in expired_rows:
            filename = row.storage_filename
            await repo.delete(row)
            await session.commit()
            await self.delete_file(filename)
            removed_count += 1

        if removed_count:
            logger.info(
                "Purged expired evidence photos",
                extra={"removed_count": removed_count, "retention_days": days},
            )
        return removed_count

