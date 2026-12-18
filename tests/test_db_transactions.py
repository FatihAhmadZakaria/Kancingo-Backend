"""Tests verifying orphan-safe cleanup when a database transaction fails."""

from __future__ import annotations

import io

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers, UploadFile

from app.core.config import Settings
from app.models.user import User
from app.policies.exception_policy import ExceptionPolicy
from app.services.ai_service import AIService
from app.services.exception_service import ExceptionService
from app.services.storage_service import StorageService
from tests.conftest import MockAIProvider, make_test_image_bytes


@pytest.mark.asyncio
async def test_db_commit_failure_rolls_back_and_deletes_uploaded_file(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = StorageService(test_settings)
    ai_provider = MockAIProvider()

    async with db_session_factory() as session:
        user = User(firebase_uid="tx_failure_user")
        session.add(user)
        await session.commit()
        await session.refresh(user)

        async def failing_commit() -> None:
            raise OperationalError("INSERT", {}, Exception("simulated database failure"))

        monkeypatch.setattr(session, "commit", failing_commit)

        service = ExceptionService(
            session=session,
            storage_service=storage,
            ai_service=AIService(settings=test_settings, provider=ai_provider, session=session),
            policy=ExceptionPolicy(test_settings),
        )

        img_bytes = make_test_image_bytes(fmt="JPEG")
        upload = UploadFile(
            file=io.BytesIO(img_bytes),
            filename="tx_fail.jpg",
            headers=Headers({"content-type": "image/jpeg"}),
        )

        with pytest.raises(OperationalError):
            await service.create_and_evaluate(
                user=user,
                reason="Uji kegagalan transaksi database.",
                requested_minutes=5,
                evidence_upload=upload,
            )

    # No orphaned evidence files may remain on disk after DB transaction failure
    remaining_files = [p for p in storage.base_dir.iterdir() if p.is_file() and p.name != ".gitkeep"]
    assert remaining_files == []
    # AI must never have been invoked if initial persistence failed
    assert ai_provider.calls == []

