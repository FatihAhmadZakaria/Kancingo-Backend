"""AI usage history and non-sensitive provider status endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import BaseAIProvider
from app.api.v1.endpoints.exceptions import get_ai_provider
from app.auth.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db_session
from app.models.user import User
from app.schemas.ai import AIProviderStatusResponse, AIUsageListResponse, AIUsageLogResponse
from app.schemas.common import ApiResponse, PaginationMeta
from app.services.ai_service import AIService

router = APIRouter(prefix="/ai", tags=["AI"])


@router.get("/status", response_model=ApiResponse[AIProviderStatusResponse])
async def get_ai_status(
    current_user: User = Depends(get_current_user),
    ai_provider: BaseAIProvider = Depends(get_ai_provider),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[AIProviderStatusResponse]:
    """Return active non-sensitive AI configuration metadata (never exposes API keys)."""
    _ = current_user
    payload = AIProviderStatusResponse(
        active_provider=ai_provider.provider_name,
        active_model=ai_provider.model_name,
        timeout_seconds=settings.ai_timeout_seconds,
        max_retries=settings.ai_max_retries,
        max_requested_minutes=settings.policy_max_requested_minutes,
        max_approved_minutes=settings.policy_max_approved_minutes,
    )
    return ApiResponse(
        data=payload,
        message="Status konfigurasi AI berhasil diambil.",
    )


@router.get("/usage", response_model=ApiResponse[AIUsageListResponse])
async def list_ai_usage(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    ai_provider: BaseAIProvider = Depends(get_ai_provider),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[AIUsageListResponse]:
    """Return authenticated user's AI usage history."""
    ai_service = AIService(settings=settings, provider=ai_provider, session=session)
    items, total = await ai_service.list_usage_for_user(
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )
    payload = AIUsageListResponse(
        items=[AIUsageLogResponse.model_validate(item) for item in items],
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        ),
    )
    return ApiResponse(
        data=payload,
        message="Riwayat penggunaan AI berhasil diambil.",
    )

