"""AI status, usage telemetry, and aggregated behavioral insight schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.policies.progression_rules import (
    GLOBAL_MAX_LEVEL,
    GLOBAL_MIN_LEVEL,
    normalize_protection_mode,
)
from app.schemas.common import PaginationMeta


class AIUsageLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: uuid.UUID | None
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost: Decimal | None
    status: str
    created_at: datetime


class AIUsageListResponse(BaseModel):
    items: list[AIUsageLogResponse]
    pagination: PaginationMeta


class AIProviderStatusResponse(BaseModel):
    active_provider: str
    active_model: str
    supports_vision: bool
    insight_provider: str
    timeout_seconds: float
    max_retries: int
    max_requested_minutes: int
    max_approved_minutes: int


class BehavioralInsightRequest(BaseModel):
    """Strictly aggregated, non-PII behavioral summary for AI insight generation.

    Never accepts email addresses, Firebase tokens, raw event histories, or database IDs.
    """

    model_config = ConfigDict(extra="forbid")

    period_days: int = Field(default=7, ge=1, le=90)
    protection_mode: str = "medium"
    current_level: int = Field(ge=GLOBAL_MIN_LEVEL, le=GLOBAL_MAX_LEVEL)
    focus_streak_days: int = Field(default=0, ge=0, le=3650)
    average_daily_screen_minutes: int = Field(ge=0, le=1440)
    average_controlled_apps_minutes: int = Field(ge=0, le=1440)
    daily_time_bank_minutes: int | None = Field(default=None, ge=15, le=1440)
    compliant_days: int = Field(default=0, ge=0, le=90)
    evaluated_days: int = Field(default=0, ge=0, le=90)
    permission_requests_count: int = Field(default=0, ge=0, le=500)
    emergency_unlock_count: int = Field(default=0, ge=0, le=500)
    violation_count: int = Field(default=0, ge=0, le=500)
    mode_changes_count: int = Field(default=0, ge=0, le=100)

    @field_validator("protection_mode")
    @classmethod
    def _validate_mode(cls, value: str) -> str:
        return normalize_protection_mode(value).value


class BehavioralInsightResponse(BaseModel):
    """Advisory behavioral insight response (never mutates user progression or Time Bank)."""

    summary: str
    observed_patterns: list[str]
    practical_recommendations: list[str]
    encouragement: str
    provider: str
    model: str
    advisory_only: bool = True
