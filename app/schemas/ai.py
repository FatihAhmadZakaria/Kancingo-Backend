"""AI usage and non-sensitive provider configuration schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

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
    timeout_seconds: float
    max_retries: int
    max_requested_minutes: int
    max_approved_minutes: int

