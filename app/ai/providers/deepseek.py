"""DeepSeek OpenAI-compatible API provider implementation.

Supports text-based behavioral insights out of the box. Multimodal image verification is
explicitly gated behind `DEEPSEEK_SUPPORTS_VISION=true` so non-vision models never pretend
to inspect images and sensitive images are never silently rerouted to another provider.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx

from app.ai.prompts.behavioral_insight import build_behavioral_insight_user_prompt
from app.ai.prompts.permission import build_permission_user_prompt
from app.ai.providers.base import (
    AIPermissionInput,
    AIPermissionProviderResult,
    BaseAIProvider,
    BehavioralInsightInput,
    BehavioralInsightProviderResult,
    parse_behavioral_insight_json_response,
    parse_permission_json_response,
)
from app.core.config import Settings
from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    AIProviderUnsupportedCapabilityError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class DeepSeekAIProvider(BaseAIProvider):
    """DeepSeek provider supporting text behavioral insights and optional vision models."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.deepseek_api_key.strip()
        self._model = settings.deepseek_model.strip() or "deepseek-chat"
        self._base_url = settings.deepseek_base_url.rstrip("/")
        self._supports_vision = settings.deepseek_supports_vision
        self._timeout = settings.effective_ai_timeout_seconds
        self._max_retries = settings.ai_max_retries
        self._backoff = settings.ai_retry_backoff_seconds
        self._external_client = http_client

    @property
    def provider_name(self) -> str:
        return "deepseek"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    def _build_permission_body(self, payload: AIPermissionInput) -> dict[str, Any]:
        user_text = build_permission_user_prompt(
            reason=payload.reason,
            requested_minutes=payload.requested_minutes,
        )
        encoded_image = base64.b64encode(payload.image_bytes).decode("ascii")
        data_uri = f"data:{payload.image_mime_type};base64,{encoded_image}"
        return {
            "model": self._model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": payload.system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                },
            ],
        }

    def _build_insight_body(self, payload: BehavioralInsightInput) -> dict[str, Any]:
        user_text = build_behavioral_insight_user_prompt(payload.aggregated_summary)
        return {
            "model": self._model,
            "temperature": 0.3,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": payload.system_prompt},
                {"role": "user", "content": user_text},
            ],
        }

    def _extract_raw_text_and_usage(
        self, data: dict[str, Any]
    ) -> tuple[str, int | None, int | None]:
        try:
            raw_text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIInvalidResponseError() from exc

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
        return (
            raw_text,
            int(input_tokens) if isinstance(input_tokens, int) else None,
            int(output_tokens) if isinstance(output_tokens, int) else None,
        )

    async def _post_chat_completions(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self._api_key:
            logger.error("DeepSeek API key is not configured.")
            raise AIProviderUnavailableError()

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }

        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                if self._external_client is not None:
                    response = await self._external_client.post(
                        url, headers=headers, json=body, timeout=self._timeout
                    )
                else:
                    async with httpx.AsyncClient(timeout=self._timeout) as client:
                        response = await client.post(url, headers=headers, json=body)

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    logger.warning(
                        "Retryable DeepSeek API status",
                        extra={"status_code": response.status_code, "attempt": attempt + 1},
                    )
                    last_error = AIProviderUnavailableError()
                elif response.status_code >= 400:
                    logger.error(
                        "DeepSeek API returned non-retryable error",
                        extra={"status_code": response.status_code},
                    )
                    raise AIProviderUnavailableError()
                else:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise AIInvalidResponseError() from exc
                    if not isinstance(data, dict):
                        raise AIInvalidResponseError()
                    return data

            except httpx.TimeoutException:
                logger.warning(
                    "DeepSeek API request timed out",
                    extra={"attempt": attempt + 1, "timeout": self._timeout},
                )
                last_error = AIProviderUnavailableError(
                    code="AI_PROVIDER_TIMEOUT",
                    message="Layanan evaluasi AI melebihi batas waktu. Silakan coba kembali.",
                )
            except httpx.HTTPError:
                logger.warning(
                    "DeepSeek API transport failure",
                    extra={"attempt": attempt + 1},
                )
                last_error = AIProviderUnavailableError()
            except (AIInvalidResponseError, AIProviderUnavailableError):
                raise

            if attempt < self._max_retries:
                delay = self._backoff * (2**attempt)
                if delay > 0:
                    await asyncio.sleep(delay)

        raise last_error or AIProviderUnavailableError()

    async def evaluate_permission(self, payload: AIPermissionInput) -> AIPermissionProviderResult:
        if not self._supports_vision:
            logger.warning(
                "Rejected image permission verification because configured DeepSeek model does not support vision.",
                extra={"model": self._model},
            )
            raise AIProviderUnsupportedCapabilityError()

        data = await self._post_chat_completions(self._build_permission_body(payload))
        raw_text, input_tokens, output_tokens = self._extract_raw_text_and_usage(data)
        evaluation = parse_permission_json_response(raw_text)
        return AIPermissionProviderResult(
            evaluation=evaluation,
            provider=self.provider_name,
            model=self.model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def generate_behavioral_insight(
        self,
        payload: BehavioralInsightInput,
    ) -> BehavioralInsightProviderResult:
        data = await self._post_chat_completions(self._build_insight_body(payload))
        raw_text, input_tokens, output_tokens = self._extract_raw_text_and_usage(data)
        insight = parse_behavioral_insight_json_response(raw_text)
        return BehavioralInsightProviderResult(
            insight=insight,
            provider=self.provider_name,
            model=self.model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
