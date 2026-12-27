"""Deterministic backend policy enforcement for AI-assisted permission verification.

Security invariant:
AI outputs are advisory recommendations only. Backend policy deterministically enforces
hard caps, PostgreSQL-backed frequency quotas, eligibility checks, and blocking risk flags.
The Android client must still validate independently before granting any local app unlock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.ai.providers.base import AIPermissionEvaluation
from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError, ValidationAppError
from app.models.permission_request import PermissionStatus

BLOCKING_RISK_FLAGS = frozenset(
    {
        "fabricated_evidence",
        "screenshot_manipulation",
        "policy_abuse",
        "unrelated_image",
        "prompt_injection",
    }
)


@dataclass(frozen=True, slots=True)
class PolicyLimits:
    """Configurable per-user or per-plan limits (ready for future subscription tiers)."""

    max_requested_minutes: int
    max_approved_minutes: int
    min_confidence_for_approval: float
    max_requests_per_hour: int
    max_requests_per_day: int


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Deterministic backend outcome derived from AI recommendation + policy rules."""

    final_status: PermissionStatus
    approved_minutes: int
    requires_manual_review: bool
    policy_notes: list[str] = field(default_factory=list)
    decision_payload: dict[str, Any] = field(default_factory=dict)


class PermissionPolicy:
    """Enforces deterministic backend rules before and after AI recommendation."""

    def __init__(self, settings: Settings, *, limits: PolicyLimits | None = None) -> None:
        self._limits = limits or PolicyLimits(
            max_requested_minutes=settings.policy_max_requested_minutes,
            max_approved_minutes=settings.policy_max_approved_minutes,
            min_confidence_for_approval=settings.policy_min_confidence_for_approval,
            max_requests_per_hour=settings.policy_max_requests_per_hour,
            max_requests_per_day=settings.policy_max_requests_per_day,
        )

    @property
    def limits(self) -> PolicyLimits:
        return self._limits

    def validate_submission(
        self,
        *,
        reason: str,
        requested_minutes: int,
        requests_last_hour: int,
        requests_last_day: int,
    ) -> str:
        """Validate user inputs and database-backed frequency quotas deterministically."""
        cleaned_reason = reason.strip()
        if len(cleaned_reason) < 5 or len(cleaned_reason) > 1000:
            raise ValidationAppError(
                code="INVALID_REASON",
                message="Alasan permintaan harus terdiri dari 5 hingga 1000 karakter.",
            )

        if requested_minutes < 1 or requested_minutes > self._limits.max_requested_minutes:
            raise ValidationAppError(
                code="INVALID_REQUESTED_MINUTES",
                message=(
                    f"Durasi tambahan yang diminta harus antara 1 hingga "
                    f"{self._limits.max_requested_minutes} menit."
                ),
            )

        if requests_last_hour >= self._limits.max_requests_per_hour:
            raise RateLimitExceededError(
                code="HOURLY_QUOTA_EXCEEDED",
                message="Batas permintaan pengecualian per jam telah tercapai.",
                retry_after_seconds=3600,
            )

        if requests_last_day >= self._limits.max_requests_per_day:
            raise RateLimitExceededError(
                code="DAILY_QUOTA_EXCEEDED",
                message="Batas permintaan pengecualian harian telah tercapai.",
                retry_after_seconds=3600,
            )

        return cleaned_reason

    def evaluate_recommendation(
        self,
        *,
        ai_output: AIPermissionEvaluation,
        requested_minutes: int,
        provider: str,
        model: str,
    ) -> PolicyDecision:
        """Apply deterministic backend rules on top of an AI recommendation."""
        notes: list[str] = []
        blocking_flags = sorted(set(ai_output.risk_flags).intersection(BLOCKING_RISK_FLAGS))

        if ai_output.recommendation == "reject":
            final_status = PermissionStatus.REJECTED
            approved_minutes = 0
            requires_manual_review = False
        elif ai_output.recommendation == "manual_review":
            final_status = PermissionStatus.PENDING
            approved_minutes = 0
            requires_manual_review = True
            notes.append("AI merekomendasikan peninjauan manual; tidak disetujui otomatis.")
        else:  # ai_output.recommendation == "approve"
            if blocking_flags:
                final_status = PermissionStatus.REJECTED
                approved_minutes = 0
                requires_manual_review = False
                notes.append(
                    "Persetujuan ditolak oleh kebijakan backend karena risk_flags kritis: "
                    f"{', '.join(blocking_flags)}."
                )
            elif ai_output.confidence < self._limits.min_confidence_for_approval:
                final_status = PermissionStatus.REJECTED
                approved_minutes = 0
                requires_manual_review = False
                notes.append(
                    "Skor confidence AI berada di bawah ambang minimum kebijakan backend."
                )
            else:
                capped_minutes = min(
                    requested_minutes,
                    ai_output.suggested_minutes,
                    self._limits.max_approved_minutes,
                )
                if capped_minutes <= 0:
                    final_status = PermissionStatus.REJECTED
                    approved_minutes = 0
                    requires_manual_review = False
                    notes.append("Durasi yang disarankan tidak valid (0 menit).")
                else:
                    if (
                        capped_minutes < ai_output.suggested_minutes
                        or capped_minutes < requested_minutes
                    ):
                        notes.append(
                            f"Durasi dibatasi oleh kebijakan backend menjadi {capped_minutes} menit."
                        )
                    final_status = PermissionStatus.APPROVED
                    approved_minutes = capped_minutes
                    requires_manual_review = False

        decision_payload: dict[str, Any] = {
            "recommendation": ai_output.recommendation,
            "confidence": ai_output.confidence,
            "suggested_minutes": ai_output.suggested_minutes,
            "approved_minutes": approved_minutes,
            "reason": ai_output.reason,
            "risk_flags": ai_output.risk_flags,
            "requires_manual_review": requires_manual_review,
            "policy_notes": notes,
            "provider": provider,
            "model": model,
            "android_validation_required": True,
        }

        return PolicyDecision(
            final_status=final_status,
            approved_minutes=approved_minutes,
            requires_manual_review=requires_manual_review,
            policy_notes=notes,
            decision_payload=decision_payload,
        )
