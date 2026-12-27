"""Google Gemini REST API provider implementation (multimodal vision + text insights)."""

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

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class GeminiAIProvider(BaseAIProvider):
    """Evaluates permission requests (multimodal) and behavioral insights via Google Gemini API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.gemini_api_key.strip()
        self._model = settings.gemini_model.strip() or "gemini-2.5-flash"
        self._supports_vision = settings.gemini_supports_vision
        self._timeout = settings.effective_ai_timeout_seconds
        self._max_retries = settings.ai_max_retries
        self._backoff = settings.ai_retry_backoff_seconds
        self._external_client = http_client

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    def _build_permission_body(self, payload: AIPermissionInput) -> dict[str, Any]:
        encoded_image = base64.b64encode(payload.image_bytes).decode("ascii")
        user_prompt = build_permission_user_prompt(
            reason=payload.reason,
            requested_minutes=payload.requested_minutes,
        )
        return {
            "systemInstruction": {"parts": [{"text": payload.system_prompt}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": user_prompt},
                        {
                            "inlineData": {
                                "mimeType": payload.image_mime_type,
                                "data": encoded_image,
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }

    def _build_insight_body(self, payload: BehavioralInsightInput) -> dict[str, Any]:
        user_prompt = build_behavioral_insight_user_prompt(payload.aggregated_summary)
        return {
            "systemInstruction": {"parts": [{"text": payload.system_prompt}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": user_prompt}],
                }
            ],
            "generationConfig": {
                "temperature": 0.3,
                "responseMimeType": "application/json",
            },
        }

    def _extract_raw_text_and_usage(
        self, data: dict[str, Any]
    ) -> tuple[str, int | None, int | None]:
        try:
            candidates = data["candidates"]
            parts = candidates[0]["content"]["parts"]
            raw_text = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise AIInvalidResponseError() from exc

        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        input_tokens = usage.get("promptTokenCount")
        output_tokens = usage.get("candidatesTokenCount")
        return (
            raw_text,
            int(input_tokens) if isinstance(input_tokens, int) else None,
            int(output_tokens) if isinstance(output_tokens, int) else None,
        )

    async def _post_generate_content(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self._api_key:
            logger.error("Gemini API key is not configured.")
            raise AIProviderUnavailableError()

        url = f"{_GEMINI_API_BASE}/{self._model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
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
                        "Retryable Gemini API status",
                        extra={"status_code": response.status_code, "attempt": attempt + 1},
                    )
                    last_error = AIProviderUnavailableError()
                elif response.status_code >= 400:
                    logger.error(
                        "Gemini API returned non-retryable error",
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
                    "Gemini API request timed out",
                    extra={"attempt": attempt + 1, "timeout": self._timeout},
                )
                last_error = AIProviderUnavailableError(
                    code="AI_PROVIDER_TIMEOUT",
                    message="Layanan evaluasi AI melebihi batas waktu. Silakan coba kembali.",
                )
            except httpx.HTTPError:
                logger.warning(
                    "Gemini API transport failure",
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
            raise AIProviderUnsupportedCapabilityError()

        data = await self._post_generate_content(self._build_permission_body(payload))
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
        data = await self._post_generate_content(self._build_insight_body(payload))
        raw_text, input_tokens, output_tokens = self._extract_raw_text_and_usage(data)
        insight = parse_behavioral_insight_json_response(raw_text)
        return BehavioralInsightProviderResult(
            insight=insight,
            provider=self.provider_name,
            model=self.model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
