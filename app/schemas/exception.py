"""Exception request and evidence metadata API schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.exception_request import ExceptionStatus
from app.schemas.common import PaginationMeta


class EvidenceMetadataResponse(BaseModel):
    """Publicly safe evidence metadata (never exposes internal filesystem path)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    mime_type: str
    file_size: int
    created_at: datetime


class AIDecisionResponse(BaseModel):
    recommendation: Literal["approve", "reject", "manual_review"]
    confidence: float = Field(ge=0.0, le=1.0)
    suggested_minutes: int = Field(ge=0)
    approved_minutes: int = Field(ge=0)
    reason: str
    risk_flags: list[str] = Field(default_factory=list)
    requires_manual_review: bool = False
    policy_notes: list[str] = Field(default_factory=list)
    provider: str
    model: str
    android_validation_required: bool = True


class ExceptionRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reason: str
    requested_minutes: int
    status: ExceptionStatus
    ai_decision: AIDecisionResponse | None = None
    evidence: EvidenceMetadataResponse | None = None
    created_at: datetime
    updated_at: datetime


class ExceptionRequestListResponse(BaseModel):
    items: list[ExceptionRequestResponse]
    pagination: PaginationMeta

