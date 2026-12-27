"""Factory resolving configured AI providers without silent cross-provider image fallback."""

from __future__ import annotations

import httpx

from app.ai.providers.base import BaseAIProvider
from app.ai.providers.deepseek import DeepSeekAIProvider
from app.ai.providers.gemini import GeminiAIProvider
from app.core.config import Settings


def create_ai_provider(
    settings: Settings,
    *,
    provider_override: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> BaseAIProvider:
    """Instantiate the configured AI provider adapter explicitly."""
    provider = (provider_override or settings.ai_provider).lower().strip()
    if provider == "gemini":
        return GeminiAIProvider(settings, http_client=http_client)
    if provider == "deepseek":
        return DeepSeekAIProvider(settings, http_client=http_client)
    raise ValueError(f"Unsupported AI provider: {provider}")
