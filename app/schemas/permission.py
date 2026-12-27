"""Permission verification metadata API schemas (no persistent image references)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.permission_request import PermissionStatus
from app.schemas.common import PaginationMeta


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


class PermissionRequestResponse(BaseModel):
    """Structured metadata-only permission decision (images are never permanently stored)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    client_request_id: str | None = None
    package_name: str | None = None
    app_name: str | None = None
    reason: str
    requested_minutes: int
    status: PermissionStatus
    ai_decision: AIDecisionResponse | None = None
    sync_revision: int | None = None
    created_at: datetime
    updated_at: datetime


class PermissionRequestListResponse(BaseModel):
    items: list[PermissionRequestResponse]
    pagination: PaginationMeta
