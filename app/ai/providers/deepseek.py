"""DeepSeek API provider implementation using async HTTPX."""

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

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class DeepSeekAIProvider(BaseAIProvider):
    """Evaluates exception requests using DeepSeek's OpenAI-compatible Chat Completions API."""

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
        self._timeout = settings.ai_timeout_seconds
        self._max_retries = settings.ai_max_retries
        self._backoff = settings.ai_retry_backoff_seconds
        self._external_client = http_client

    @property
    def provider_name(self) -> str:
        return "deepseek"

    @property
    def model_name(self) -> str:
        return self._model

    def _build_request_body(self, payload: AIEvaluationInput) -> dict[str, Any]:
        user_text = (
            "Evaluasi permintaan pengecualian aplikasi berikut dan kembalikan HANYA JSON valid.\n"
            f"Alasan pengguna: {payload.reason}\n"
            f"Menit tambahan yang diminta: {payload.requested_minutes}\n"
        )

        if self._supports_vision:
            encoded_image = base64.b64encode(payload.image_bytes).decode("ascii")
            data_uri = f"data:{payload.image_mime_type};base64,{encoded_image}"
            user_content: Any = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]
        else:
            user_content = (
                f"{user_text}"
                f"Catatan bukti foto: pengguna melampirkan gambar bertipe {payload.image_mime_type} "
                f"berukuran {len(payload.image_bytes)} byte, namun model teks aktif tidak dapat "
                "memeriksa piksel gambar secara visual. Pertimbangkan hal ini secara hati-hati "
                "dan sertakan 'vision_unavailable' pada risk_flags."
            )

        return {
            "model": self._model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": payload.system_prompt},
                {"role": "user", "content": user_content},
            ],
        }

    def _extract_result(self, data: dict[str, Any]) -> AIProviderResult:
        try:
            raw_text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIInvalidResponseError() from exc

        evaluation = parse_ai_json_response(raw_text)

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")

        return AIProviderResult(
            evaluation=evaluation,
            provider=self.provider_name,
            model=self.model_name,
            input_tokens=int(input_tokens) if isinstance(input_tokens, int) else None,
            output_tokens=int(output_tokens) if isinstance(output_tokens, int) else None,
        )

    async def evaluate_exception(self, payload: AIEvaluationInput) -> AIProviderResult:
        if not self._api_key:
            logger.error("DeepSeek API key is not configured.")
            raise AIProviderUnavailableError()

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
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
                    return self._extract_result(data)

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

