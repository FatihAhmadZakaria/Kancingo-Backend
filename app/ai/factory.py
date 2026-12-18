"""Factory resolving the configured AI provider adapter."""

from __future__ import annotations

import httpx

from app.ai.base import BaseAIProvider
from app.ai.providers.deepseek import DeepSeekAIProvider
from app.ai.providers.gemini import GeminiAIProvider
from app.core.config import Settings


def create_ai_provider(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> BaseAIProvider:
    """Instantiate the active AI provider configured via AI_PROVIDER."""
    provider = settings.ai_provider.lower().strip()
    if provider == "gemini":
        return GeminiAIProvider(settings, http_client=http_client)
    if provider == "deepseek":
        return DeepSeekAIProvider(settings, http_client=http_client)
    raise ValueError(f"Unsupported AI provider: {settings.ai_provider}")

