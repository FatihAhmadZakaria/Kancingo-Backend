"""Tests for private file storage, EXIF stripping, path traversal guard, and 30-day retention."""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers, UploadFile

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.database.base import utc_now
from app.models.evidence import EvidencePhoto
from app.models.exception_request import ExceptionRequest, ExceptionStatus
from app.models.user import User
from app.services.storage_service import StorageService
from tests.conftest import make_test_image_bytes


@pytest.mark.asyncio
async def test_storage_strips_exif_and_prevents_path_traversal(test_settings: Settings) -> None:
    storage = StorageService(test_settings)
    raw_with_exif = make_test_image_bytes(fmt="JPEG", include_exif=True)
    assert b"SensitiveGPSCameraModel" in raw_with_exif

    upload = UploadFile(
        file=io.BytesIO(raw_with_exif),
        filename="../../etc/passwd.jpg",
        headers=Headers({"content-type": "image/jpeg"}),
    )
    processed = await storage.validate_and_prepare_upload(upload)
    stored = await storage.save_processed_evidence(processed)

    # EXIF metadata must be completely stripped
    assert b"SensitiveGPSCameraModel" not in stored.sanitized_bytes
    with Image.open(io.BytesIO(stored.sanitized_bytes)) as clean_img:
        assert len(clean_img.getexif()) == 0

    # Stored filename must be random UUID-based, never the user filename
    assert stored.storage_filename.endswith(".jpg")
    assert "passwd" not in stored.storage_filename

    # Path traversal attempts must be rejected
    with pytest.raises(NotFoundError):
        storage.get_existing_file_path("../secret.jpg")
    with pytest.raises(NotFoundError):
        storage.get_existing_file_path("..\\..\\windows\\win.ini")


@pytest.mark.asyncio
async def test_retention_cleanup_deletes_expired_evidence_only(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    storage = StorageService(test_settings)
    img_bytes = make_test_image_bytes(fmt="PNG")

    old_upload = UploadFile(
        file=io.BytesIO(img_bytes),
        filename="old.png",
        headers=Headers({"content-type": "image/png"}),
    )
    fresh_upload = UploadFile(
        file=io.BytesIO(img_bytes),
        filename="fresh.png",
        headers=Headers({"content-type": "image/png"}),
    )
    old_stored = await storage.save_processed_evidence(
        await storage.validate_and_prepare_upload(old_upload)
    )
    fresh_stored = await storage.save_processed_evidence(
        await storage.validate_and_prepare_upload(fresh_upload)
    )

    async with db_session_factory() as session:
        user = User(firebase_uid="retention_user")
        session.add(user)
        await session.flush()

        req_old = ExceptionRequest(
            user_id=user.id,
            reason="Permintaan lama 40 hari lalu.",
            requested_minutes=5,
            status=ExceptionStatus.APPROVED,
        )
        req_fresh = ExceptionRequest(
            user_id=user.id,
            reason="Permintaan baru 1 hari lalu.",
            requested_minutes=5,
            status=ExceptionStatus.APPROVED,
        )
        session.add_all([req_old, req_fresh])
        await session.flush()

        old_ev = EvidencePhoto(
            request_id=req_old.id,
            storage_filename=old_stored.storage_filename,
            original_filename="old.png",
            mime_type="image/png",
            file_size=old_stored.file_size,
            created_at=utc_now() - timedelta(days=40),
        )
        fresh_ev = EvidencePhoto(
            request_id=req_fresh.id,
            storage_filename=fresh_stored.storage_filename,
            original_filename="fresh.png",
            mime_type="image/png",
            file_size=fresh_stored.file_size,
            created_at=utc_now() - timedelta(days=1),
        )
        session.add_all([old_ev, fresh_ev])
        await session.commit()

        removed = await storage.purge_expired_evidence(session, retention_days=30)
        assert removed == 1

    # Expired file deleted from disk; fresh file remains
    assert not (storage.base_dir / old_stored.storage_filename).exists()
    assert (storage.base_dir / fresh_stored.storage_filename).exists()

