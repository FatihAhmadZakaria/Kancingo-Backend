"""Authenticated user reference endpoint preserving Android compatibility."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.models.user import User
from app.schemas.common import ApiResponse
from app.schemas.user import PolicyLimitsResponse, UserMeResponse

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=ApiResponse[UserMeResponse])
async def get_current_user_profile(
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[UserMeResponse]:
    """Return the authenticated backend user reference and active policy limits.

    Profile identity stays in Firebase Authentication; Time Bank and App Locker remain
    offline-first on Android. Permission images are processed temporarily (retention = 0 days).
    """
    payload = UserMeResponse(
        id=current_user.id,
        firebase_uid=current_user.firebase_uid,
        created_at=current_user.created_at,
        updated_at=current_user.updated_at,
        policy_limits=PolicyLimitsResponse(
            max_requested_minutes=settings.policy_max_requested_minutes,
            max_approved_minutes=settings.policy_max_approved_minutes,
            max_requests_per_hour=settings.policy_max_requests_per_hour,
            max_requests_per_day=settings.policy_max_requests_per_day,
            evidence_retention_days=0,
        ),
    )
    return ApiResponse(
        data=payload,
        message="Data pengguna berhasil diambil.",
    )
