"""AI orchestration service handling permission verification, behavioral insights, and audit logging."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompts.behavioral_insight import BEHAVIORAL_INSIGHT_SYSTEM_PROMPT
from app.ai.prompts.permission import DEFAULT_PERMISSION_SYSTEM_PROMPT
from app.ai.providers.base import (
    AIPermissionInput,
    AIPermissionProviderResult,
    BaseAIProvider,
    BehavioralInsightInput,
    BehavioralInsightProviderResult,
)
from app.core.config import Settings
from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    AIProviderUnsupportedCapabilityError,
)
from app.core.logging import get_logger
from app.models.ai_usage import AIUsageLog
from app.repositories.ai_usage_repository import AIUsageRepository

logger = get_logger(__name__)

_ONE_MILLION = Decimal("1000000")


class AIService:
    """Coordinates AI provider invocations and persists non-sensitive AI usage telemetry."""

    def __init__(
        self,
        *,
        settings: Settings,
        provider: BaseAIProvider,
        session: AsyncSession,
    ) -> None:
        self._settings = settings
        self._provider = provider
        self._usage_repo = AIUsageRepository(session)
        self._session = session

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    @property
    def model_name(self) -> str:
        return self._provider.model_name

    @property
    def supports_vision(self) -> bool:
        return self._provider.supports_vision

    def _estimate_cost(
        self,
        *,
        provider: str,
        input_tokens: int | None,
        output_tokens: int | None,
    ) -> Decimal | None:
        """Compute cost estimate ONLY when explicit pricing config and token counts are present."""
        if input_tokens is None or output_tokens is None:
            return None

        if provider == "gemini":
            in_rate = self._settings.gemini_input_cost_per_1m_tokens
            out_rate = self._settings.gemini_output_cost_per_1m_tokens
        elif provider == "deepseek":
            in_rate = self._settings.deepseek_input_cost_per_1m_tokens
            out_rate = self._settings.deepseek_output_cost_per_1m_tokens
        else:
            return None

        if in_rate is None or out_rate is None:
            return None

        cost = (
            (Decimal(input_tokens) * Decimal(str(in_rate)))
            + (Decimal(output_tokens) * Decimal(str(out_rate)))
        ) / _ONE_MILLION
        return cost.quantize(Decimal("0.00000001"))

    async def _record_usage(
        self,
        *,
        user_id: uuid.UUID,
        request_id: uuid.UUID | None,
        status: str,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        estimated_cost = self._estimate_cost(
            provider=self._provider.provider_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        log_entry = AIUsageLog(
            user_id=user_id,
            request_id=request_id,
            provider=self._provider.provider_name,
            model=self._provider.model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=estimated_cost,
            status=status,
        )
        self._usage_repo.add(log_entry)
        await self._session.flush()

    async def evaluate_permission_request(
        self,
        *,
        user_id: uuid.UUID,
        request_id: uuid.UUID,
        reason: str,
        requested_minutes: int,
        image_bytes: bytes,
        image_mime_type: str,
    ) -> AIPermissionProviderResult:
        """Invoke multimodal AI provider for ephemeral permission verification.

        Never silently falls back to another provider with sensitive image data.
        """
        if not self._provider.supports_vision:
            await self._record_usage(
                user_id=user_id,
                request_id=request_id,
                status="unsupported_capability",
            )
            raise AIProviderUnsupportedCapabilityError()

        system_prompt = (
            self._settings.ai_system_prompt.strip() or DEFAULT_PERMISSION_SYSTEM_PROMPT
        )
        payload = AIPermissionInput(
            reason=reason,
            requested_minutes=requested_minutes,
            image_bytes=image_bytes,
            image_mime_type=image_mime_type,
            system_prompt=system_prompt,
        )

        try:
            result = await self._provider.evaluate_permission(payload)
        except AIInvalidResponseError:
            await self._record_usage(
                user_id=user_id,
                request_id=request_id,
                status="invalid_response",
            )
            logger.warning(
                "AI provider returned invalid structured response",
                extra={
                    "provider": self._provider.provider_name,
                    "model": self._provider.model_name,
                    "request_id": str(request_id),
                },
            )
            raise
        except AIProviderUnsupportedCapabilityError:
            await self._record_usage(
                user_id=user_id,
                request_id=request_id,
                status="unsupported_capability",
            )
            raise
        except AIProviderUnavailableError as exc:
            status_label = "timeout" if exc.code == "AI_PROVIDER_TIMEOUT" else "provider_error"
            await self._record_usage(
                user_id=user_id,
                request_id=request_id,
                status=status_label,
            )
            logger.error(
                "AI provider unavailable",
                extra={
                    "provider": self._provider.provider_name,
                    "model": self._provider.model_name,
                    "request_id": str(request_id),
                    "error_code": exc.code,
                },
            )
            raise

        await self._record_usage(
            user_id=user_id,
            request_id=request_id,
            status="success",
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        return result

    async def generate_behavioral_insight(
        self,
        *,
        user_id: uuid.UUID,
        aggregated_summary: dict[str, Any],
    ) -> BehavioralInsightProviderResult:
        """Generate advisory behavioral insights from strictly aggregated, non-PII metrics."""
        payload = BehavioralInsightInput(
            aggregated_summary=aggregated_summary,
            system_prompt=BEHAVIORAL_INSIGHT_SYSTEM_PROMPT,
        )

        try:
            result = await self._provider.generate_behavioral_insight(payload)
        except AIInvalidResponseError:
            await self._record_usage(
                user_id=user_id,
                request_id=None,
                status="insight_invalid_response",
            )
            await self._session.commit()
            raise
        except AIProviderUnavailableError as exc:
            status_label = (
                "insight_timeout" if exc.code == "AI_PROVIDER_TIMEOUT" else "insight_provider_error"
            )
            await self._record_usage(
                user_id=user_id,
                request_id=None,
                status=status_label,
            )
            await self._session.commit()
            raise

        await self._record_usage(
            user_id=user_id,
            request_id=None,
            status="insight_success",
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        await self._session.commit()
        return result

    async def list_usage_for_user(
        self,
        *,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AIUsageLog], int]:
        return await self._usage_repo.list_for_user(
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
