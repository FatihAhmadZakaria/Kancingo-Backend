"""Google Gemini REST API provider implementation using async HTTPX."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx

from app.ai.base import (
    AIEvaluationInput,
    AIProviderResult,
    BaseAIProvider,
    parse_ai_json_response,
)
from app.core.config import Settings
from app.core.exceptions import AIInvalidResponseError, AIProviderUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class GeminiAIProvider(BaseAIProvider):
    """Evaluates exception requests using the Google Gemini API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.gemini_api_key.strip()
        self._model = settings.gemini_model.strip() or "gemini-2.5-flash"
        self._timeout = settings.ai_timeout_seconds
        self._max_retries = settings.ai_max_retries
        self._backoff = settings.ai_retry_backoff_seconds
        self._external_client = http_client

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    def _build_request_body(self, payload: AIEvaluationInput) -> dict[str, Any]:
        encoded_image = base64.b64encode(payload.image_bytes).decode("ascii")
        user_prompt = (
            "Evaluasi permintaan pengecualian aplikasi berikut dan kembalikan HANYA JSON valid.\n"
            f"Alasan pengguna: {payload.reason}\n"
            f"Menit tambahan yang diminta: {payload.requested_minutes}\n"
            "Periksa konsistensi alasan dengan foto bukti yang dilampirkan."
        )
        return {
            "systemInstruction": {
                "parts": [{"text": payload.system_prompt}],
            },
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

    def _extract_result(self, data: dict[str, Any]) -> AIProviderResult:
        try:
            candidates = data["candidates"]
            parts = candidates[0]["content"]["parts"]
            raw_text = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise AIInvalidResponseError() from exc

        evaluation = parse_ai_json_response(raw_text)

        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        input_tokens = usage.get("promptTokenCount")
        output_tokens = usage.get("candidatesTokenCount")

        return AIProviderResult(
            evaluation=evaluation,
            provider=self.provider_name,
            model=self.model_name,
            input_tokens=int(input_tokens) if isinstance(input_tokens, int) else None,
            output_tokens=int(output_tokens) if isinstance(output_tokens, int) else None,
        )

    async def evaluate_exception(self, payload: AIEvaluationInput) -> AIProviderResult:
        if not self._api_key:
            logger.error("Gemini API key is not configured.")
            raise AIProviderUnavailableError()

        url = f"{_GEMINI_API_BASE}/{self._model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        body = self._build_request_body(payload)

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
                    return self._extract_result(data)

            except httpx.TimeoutException as exc:
                logger.warning(
                    "Gemini API request timed out",
                    extra={"attempt": attempt + 1, "timeout": self._timeout},
                )
                last_error = AIProviderUnavailableError(
                    code="AI_PROVIDER_TIMEOUT",
                    message="Layanan evaluasi AI melebihi batas waktu. Silakan coba kembali.",
                )
            except httpx.HTTPError as exc:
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

