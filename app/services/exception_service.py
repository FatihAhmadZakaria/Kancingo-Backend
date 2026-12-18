"""Core domain orchestration for exception requests, evidence storage, AI evaluation, and policy."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Literal

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.database.base import utc_now
from app.models.evidence import EvidencePhoto
from app.models.exception_request import ExceptionRequest, ExceptionStatus
from app.models.user import User
from app.policies.exception_policy import ExceptionPolicy
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.exception_repository import ExceptionRepository
from app.services.ai_service import AIService
from app.services.storage_service import StorageService

logger = get_logger(__name__)


class ExceptionService:
    """Orchestrates the lifecycle of Kancingo exception requests."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        storage_service: StorageService,
        ai_service: AIService,
        policy: ExceptionPolicy,
    ) -> None:
        self._session = session
        self._storage = storage_service
        self._ai_service = ai_service
        self._policy = policy
        self._exception_repo = ExceptionRepository(session)
        self._evidence_repo = EvidenceRepository(session)

    async def create_and_evaluate(
        self,
        *,
        user: User,
        reason: str,
        requested_minutes: int,
        evidence_upload: UploadFile,
    ) -> ExceptionRequest:
        """Execute full exception request pipeline with orphan-safe persistence."""
        user_id = user.id
        now = utc_now()
        requests_last_hour = await self._exception_repo.count_for_user_since(
            user_id=user_id,
            since=now - timedelta(hours=1),
        )
        requests_last_day = await self._exception_repo.count_for_user_since(
            user_id=user_id,
            since=now - timedelta(days=1),
        )

        cleaned_reason = self._policy.validate_submission(
            reason=reason,
            requested_minutes=requested_minutes,
            requests_last_hour=requests_last_hour,
            requests_last_day=requests_last_day,
        )

        # Validate file type, magic bytes, size limit, and strip EXIF before saving
        processed_evidence = await self._storage.validate_and_prepare_upload(evidence_upload)
        stored_file = await self._storage.save_processed_evidence(processed_evidence)

        # Persist initial pending request + evidence metadata atomically; clean up file on DB error
        try:
            exception_req = ExceptionRequest(
                user_id=user_id,
                reason=cleaned_reason,
                requested_minutes=requested_minutes,
                status=ExceptionStatus.PENDING,
            )
            self._exception_repo.add(exception_req)
            await self._session.flush()

            evidence_row = EvidencePhoto(
                request_id=exception_req.id,
                storage_filename=stored_file.storage_filename,
                original_filename=stored_file.original_filename,
                mime_type=stored_file.mime_type,
                file_size=stored_file.file_size,
            )
            self._evidence_repo.add(evidence_row)
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            await self._storage.delete_file(stored_file.storage_filename)
            logger.error(
                "Database transaction failed while creating exception request; rolled back evidence file.",
                exc_info=True,
                extra={"user_id": str(user_id)},
            )
            raise

        # Mark as processing so concurrent DELETE is blocked while AI evaluates
        exception_req.status = ExceptionStatus.PROCESSING
        await self._session.commit()

        # Call AI provider; never auto-approve on provider failure
        try:
            ai_result = await self._ai_service.evaluate_exception_request(
                user_id=user_id,
                request_id=exception_req.id,
                reason=cleaned_reason,
                requested_minutes=requested_minutes,
                image_bytes=stored_file.sanitized_bytes,
                image_mime_type=stored_file.mime_type,
            )
        except (AIProviderUnavailableError, AIInvalidResponseError) as exc:
            exception_req.status = ExceptionStatus.FAILED
            await self._session.commit()

            failure_details = {
                "request_id": str(exception_req.id),
                "status": ExceptionStatus.FAILED.value,
                "retryable": True,
            }
            if isinstance(exc, AIInvalidResponseError):
                raise AIInvalidResponseError(
                    code=exc.code,
                    message=exc.message,
                    details=failure_details,
                ) from exc
            raise AIProviderUnavailableError(
                code=exc.code,
                message=exc.message,
                details=failure_details,
            ) from exc

        # Apply deterministic backend policy to AI recommendation
        policy_decision = self._policy.evaluate_recommendation(
            ai_output=ai_result.evaluation,
            requested_minutes=requested_minutes,
            provider=ai_result.provider,
            model=ai_result.model,
        )

        exception_req.status = policy_decision.final_status
        exception_req.ai_decision = policy_decision.decision_payload
        await self._session.commit()

        loaded = await self._exception_repo.get_by_id(exception_req.id)
        assert loaded is not None
        return loaded

    async def list_requests(
        self,
        *,
        user: User,
        status: ExceptionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> tuple[list[ExceptionRequest], int]:
        return await self._exception_repo.list_for_user(
            user_id=user.id,
            status=status,
            limit=limit,
            offset=offset,
            sort_order=sort_order,
        )

    async def get_request_for_user(
        self,
        *,
        user: User,
        request_id: uuid.UUID,
    ) -> ExceptionRequest:
        request_obj = await self._exception_repo.get_by_id(request_id)
        if request_obj is None:
            raise NotFoundError(
                code="EXCEPTION_REQUEST_NOT_FOUND",
                message="Permintaan pengecualian tidak ditemukan.",
            )
        if request_obj.user_id != user.id:
            raise AuthorizationError(
                code="FORBIDDEN",
                message="Anda tidak memiliki izin untuk mengakses permintaan ini.",
            )
        return request_obj

    async def get_evidence_for_user(
        self,
        *,
        user: User,
        request_id: uuid.UUID,
    ) -> tuple[EvidencePhoto, Path]:
        request_obj = await self.get_request_for_user(user=user, request_id=request_id)
        evidence = request_obj.evidence
        if evidence is None:
            raise NotFoundError(
                code="EVIDENCE_NOT_FOUND",
                message="Foto bukti tidak tersedia untuk permintaan ini.",
            )
        file_path = self._storage.get_existing_file_path(evidence.storage_filename)
        return evidence, file_path

    async def delete_request_for_user(
        self,
        *,
        user: User,
        request_id: uuid.UUID,
    ) -> None:
        request_obj = await self.get_request_for_user(user=user, request_id=request_id)
        if request_obj.status == ExceptionStatus.PROCESSING:
            raise ConflictError(
                code="REQUEST_IN_PROCESSING",
                message="Permintaan yang sedang diproses tidak dapat dihapus.",
            )

        storage_filename = request_obj.evidence.storage_filename if request_obj.evidence else None
        await self._exception_repo.delete(request_obj)
        await self._session.commit()

        if storage_filename:
            await self._storage.delete_file(storage_filename)

