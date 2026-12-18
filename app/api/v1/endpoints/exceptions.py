"""Exception request endpoints: create, list, detail, private evidence streaming, and delete."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import BaseAIProvider
from app.ai.factory import create_ai_provider
from app.auth.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.database.session import get_db_session
from app.models.exception_request import ExceptionStatus
from app.models.user import User
from app.policies.exception_policy import ExceptionPolicy
from app.schemas.common import ApiResponse, PaginationMeta
from app.schemas.exception import ExceptionRequestListResponse, ExceptionRequestResponse
from app.services.ai_service import AIService
from app.services.exception_service import ExceptionService
from app.services.storage_service import StorageService

router = APIRouter(prefix="/exceptions", tags=["Exception Requests"])


def get_ai_provider(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> BaseAIProvider:
    provider = getattr(request.app.state, "ai_provider", None)
    if provider is None:
        provider = create_ai_provider(settings)
        request.app.state.ai_provider = provider
    return provider


def get_rate_limiter(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> SlidingWindowRateLimiter:
    limiter = getattr(request.app.state, "ai_rate_limiter", None)
    if limiter is None:
        limiter = SlidingWindowRateLimiter(
            max_requests=settings.rate_limit_ai_requests,
            window_seconds=settings.rate_limit_ai_window_seconds,
        )
        request.app.state.ai_rate_limiter = limiter
    return limiter


def get_exception_service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    ai_provider: BaseAIProvider = Depends(get_ai_provider),
) -> ExceptionService:
    storage_service = StorageService(settings)
    ai_service = AIService(settings=settings, provider=ai_provider, session=session)
    policy = ExceptionPolicy(settings)
    return ExceptionService(
        session=session,
        storage_service=storage_service,
        ai_service=ai_service,
        policy=policy,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResponse[ExceptionRequestResponse],
)
async def create_exception_request(
    reason: str = Form(..., min_length=1, max_length=1000),
    requested_minutes: int = Form(..., ge=1, le=180),
    evidence: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    rate_limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiResponse[ExceptionRequestResponse]:
    """Submit a new temporary exception request with private evidence photo."""
    await rate_limiter.check_and_record(f"ai_exception:{current_user.id}")

    created = await service.create_and_evaluate(
        user=current_user,
        reason=reason,
        requested_minutes=requested_minutes,
        evidence_upload=evidence,
    )
    return ApiResponse(
        data=ExceptionRequestResponse.model_validate(created),
        message="Permintaan pengecualian berhasil diproses.",
    )


@router.get("", response_model=ApiResponse[ExceptionRequestListResponse])
async def list_exception_requests(
    status_filter: ExceptionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    current_user: User = Depends(get_current_user),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiResponse[ExceptionRequestListResponse]:
    """List paginated exception request history belonging strictly to the authenticated user."""
    items, total = await service.list_requests(
        user=current_user,
        status=status_filter,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
    )
    payload = ExceptionRequestListResponse(
        items=[ExceptionRequestResponse.model_validate(item) for item in items],
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        ),
    )
    return ApiResponse(
        data=payload,
        message="Riwayat permintaan berhasil diambil.",
    )


@router.get("/{request_id}", response_model=ApiResponse[ExceptionRequestResponse])
async def get_exception_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiResponse[ExceptionRequestResponse]:
    """Retrieve a single exception request after verifying user ownership."""
    request_obj = await service.get_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data=ExceptionRequestResponse.model_validate(request_obj),
        message="Detail permintaan berhasil diambil.",
    )


@router.get("/{request_id}/evidence")
async def get_exception_evidence(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: ExceptionService = Depends(get_exception_service),
) -> FileResponse:
    """Stream private evidence photo strictly after authentication and ownership check."""
    evidence, file_path = await service.get_evidence_for_user(
        user=current_user,
        request_id=request_id,
    )
    ext = file_path.suffix.lstrip(".") or "bin"
    return FileResponse(
        path=str(file_path),
        media_type=evidence.mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'inline; filename="evidence.{ext}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{request_id}", response_model=ApiResponse[dict])
async def delete_exception_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiResponse[dict]:
    """Delete a user-owned exception request and its private evidence photo if not processing."""
    await service.delete_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data={"deleted_id": str(request_id)},
        message="Permintaan pengecualian berhasil dihapus.",
    )

