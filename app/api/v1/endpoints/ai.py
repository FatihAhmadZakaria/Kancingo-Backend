"""AI provider metadata, usage history, and aggregated behavioral insight endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers.base import BaseAIProvider
from app.api.dependencies import (
    get_ai_provider,
    get_current_user,
    get_insight_ai_provider,
)
from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.user import User
from app.schemas.ai import (
    AIProviderStatusResponse,
    AIUsageListResponse,
    AIUsageLogResponse,
    BehavioralInsightRequest,
    BehavioralInsightResponse,
)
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
        supports_vision=ai_provider.supports_vision,
        insight_provider=settings.effective_insight_provider,
        timeout_seconds=settings.effective_ai_timeout_seconds,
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


@router.post("/behavioral-insight", response_model=ApiResponse[BehavioralInsightResponse])
async def generate_behavioral_insight(
    body: BehavioralInsightRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    insight_provider: BaseAIProvider = Depends(get_insight_ai_provider),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[BehavioralInsightResponse]:
    """Generate advisory behavioral insights from strictly aggregated, non-PII summaries.

    Does not modify the user's level, quota, punishment history, or Time Bank balance.
    """
    ai_service = AIService(settings=settings, provider=insight_provider, session=session)
    result = await ai_service.generate_behavioral_insight(
        user_id=current_user.id,
        aggregated_summary=body.model_dump(mode="json"),
    )
    payload = BehavioralInsightResponse(
        summary=result.insight.summary,
        observed_patterns=result.insight.observed_patterns,
        practical_recommendations=result.insight.practical_recommendations,
        encouragement=result.insight.encouragement,
        provider=result.provider,
        model=result.model,
        advisory_only=True,
    )
    return ApiResponse(
        data=payload,
        message="Analisis perilaku berhasil dihasilkan.",
    )
