"""AI permission verification service with strictly ephemeral in-memory image processing.

Zero persistent image storage invariant:
- Uploaded evidence images are validated and EXIF-stripped in memory ONLY.
- Image bytes are never written to PostgreSQL, local disk, or external object storage.
- Ephemeral buffers are deterministically wiped and released in a `finally` block on both
  success and error paths.
- Only structured decision metadata is persisted to the database.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Literal

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.image_processor import TemporaryImageProcessor
from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    AIProviderUnsupportedCapabilityError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.db.base import utc_now
from app.models.permission_request import PermissionRequest, PermissionStatus
from app.models.user import User
from app.policies.permission_policy import PermissionPolicy
from app.repositories.permission_repository import PermissionRepository
from app.repositories.sync_repository import SyncRepository
from app.services.ai_service import AIService

logger = get_logger(__name__)


class PermissionService:
    """Orchestrates ephemeral AI permission verification and structured decision history."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        image_processor: TemporaryImageProcessor,
        ai_service: AIService,
        policy: PermissionPolicy,
    ) -> None:
        self._session = session
        self._image_processor = image_processor
        self._ai_service = ai_service
        self._policy = policy
        self._permission_repo = PermissionRepository(session)
        self._sync_repo = SyncRepository(session)

    async def verify_and_record(
        self,
        *,
        user: User,
        reason: str,
        requested_minutes: int,
        evidence_upload: UploadFile,
        client_request_id: str | None = None,
        package_name: str | None = None,
        app_name: str | None = None,
    ) -> PermissionRequest:
        """Execute bounded request-response AI permission verification without storing images."""
        cleaned_client_id = client_request_id.strip() if client_request_id else None
        if cleaned_client_id:
            existing = await self._permission_repo.get_by_client_request_id(
                user_id=user.id,
                client_request_id=cleaned_client_id,
            )
            if existing is not None:
                return existing

        now = utc_now()
        requests_last_hour = await self._permission_repo.count_for_user_since(
            user_id=user.id,
            since=now - timedelta(hours=1),
        )
        requests_last_day = await self._permission_repo.count_for_user_since(
            user_id=user.id,
            since=now - timedelta(days=1),
        )

        cleaned_reason = self._policy.validate_submission(
            reason=reason,
            requested_minutes=requested_minutes,
            requests_last_hour=requests_last_hour,
            requests_last_day=requests_last_day,
        )

        # Validate & strip EXIF strictly in memory; buffer is guaranteed released in `finally`
        ephemeral_image = await self._image_processor.process_upload(evidence_upload)
        try:
            sync_state = await self._sync_repo.get_or_create_sync_state(user.id)
            sync_state.sync_revision += 1

            permission_req = PermissionRequest(
                user_id=user.id,
                client_request_id=cleaned_client_id,
                package_name=package_name.strip()[:255] if package_name and package_name.strip() else None,
                app_name=app_name.strip()[:255] if app_name and app_name.strip() else None,
                reason=cleaned_reason,
                requested_minutes=requested_minutes,
                status=PermissionStatus.PROCESSING,
                sync_revision=sync_state.sync_revision,
            )
            self._permission_repo.add(permission_req)
            await self._session.commit()

            try:
                ai_result = await self._ai_service.evaluate_permission_request(
                    user_id=user.id,
                    request_id=permission_req.id,
                    reason=cleaned_reason,
                    requested_minutes=requested_minutes,
                    image_bytes=ephemeral_image.data,
                    image_mime_type=ephemeral_image.mime_type,
                )
            except (
                AIProviderUnavailableError,
                AIProviderUnsupportedCapabilityError,
                AIInvalidResponseError,
            ) as exc:
                permission_req.status = PermissionStatus.FAILED
                await self._session.commit()

                failure_details = {
                    "request_id": str(permission_req.id),
                    "status": PermissionStatus.FAILED.value,
                    "retryable": not isinstance(exc, AIProviderUnsupportedCapabilityError),
                }
                if isinstance(exc, AIInvalidResponseError):
                    raise AIInvalidResponseError(
                        code=exc.code,
                        message=exc.message,
                        details=failure_details,
                    ) from exc
                if isinstance(exc, AIProviderUnsupportedCapabilityError):
                    raise AIProviderUnsupportedCapabilityError(
                        code=exc.code,
                        message=exc.message,
                        details=failure_details,
                    ) from exc
                raise AIProviderUnavailableError(
                    code=exc.code,
                    message=exc.message,
                    details=failure_details,
                ) from exc
        finally:
            # Always wipe and release temporary image bytes immediately after AI processing
            ephemeral_image.release()

        # Apply deterministic backend policy on top of advisory AI recommendation
        policy_decision = self._policy.evaluate_recommendation(
            ai_output=ai_result.evaluation,
            requested_minutes=requested_minutes,
            provider=ai_result.provider,
            model=ai_result.model,
        )

        permission_req.status = policy_decision.final_status
        permission_req.ai_decision = policy_decision.decision_payload
        await self._session.commit()

        loaded = await self._permission_repo.get_by_id(permission_req.id)
        assert loaded is not None
        return loaded

    async def list_requests(
        self,
        *,
        user: User,
        status: PermissionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> tuple[list[PermissionRequest], int]:
        return await self._permission_repo.list_for_user(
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
    ) -> PermissionRequest:
        request_obj = await self._permission_repo.get_by_id(request_id)
        if request_obj is None:
            raise NotFoundError(
                code="PERMISSION_REQUEST_NOT_FOUND",
                message="Permintaan izin tidak ditemukan.",
            )
        if request_obj.user_id != user.id:
            raise AuthorizationError(
                code="FORBIDDEN",
                message="Anda tidak memiliki izin untuk mengakses permintaan ini.",
            )
        return request_obj

    async def delete_request_for_user(
        self,
        *,
        user: User,
        request_id: uuid.UUID,
    ) -> None:
        request_obj = await self.get_request_for_user(user=user, request_id=request_id)
        if request_obj.status == PermissionStatus.PROCESSING:
            raise ConflictError(
                code="REQUEST_IN_PROCESSING",
                message="Permintaan yang sedang diproses tidak dapat dihapus.",
            )

        await self._permission_repo.delete(request_obj)
        await self._session.commit()
