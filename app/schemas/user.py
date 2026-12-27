"""User API response schemas preserving full Android compatibility."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PolicyLimitsResponse(BaseModel):
    max_requested_minutes: int
    max_approved_minutes: int
    max_requests_per_hour: int
    max_requests_per_day: int
    # Preserved for Android UserMeDto compatibility; always 0 because images are never stored permanently
    evidence_retention_days: int = 0


class UserMeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firebase_uid: str
    created_at: datetime
    updated_at: datetime
    policy_limits: PolicyLimitsResponse
