"""Abstract AI provider contract and strict structured JSON output validation."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.exceptions import AIInvalidResponseError

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class AIEvaluationOutput(BaseModel):
    """Strict schema required from every AI provider response."""

    model_config = ConfigDict(extra="forbid")

    recommendation: Literal["approve", "reject", "manual_review"]
    confidence: float = Field(ge=0.0, le=1.0)
    suggested_minutes: int = Field(ge=0, le=180)
    reason: str = Field(min_length=1, max_length=1000)
    risk_flags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be empty")
        return stripped

    @field_validator("risk_flags")
    @classmethod
    def _clean_flags(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("risk_flags entries must be strings")
            flag = item.strip().lower()
            if flag:
                cleaned.append(flag[:64])
        return cleaned


@dataclass(frozen=True, slots=True)
class AIEvaluationInput:
    """Data forwarded to an AI provider for exception recommendation."""

    reason: str
    requested_minutes: int
    image_bytes: bytes
    image_mime_type: str
    system_prompt: str


@dataclass(frozen=True, slots=True)
class AIProviderResult:
    """Validated AI output combined with provider token usage telemetry."""

    evaluation: AIEvaluationOutput
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


def parse_ai_json_response(raw_text: str) -> AIEvaluationOutput:
    """Parse and validate raw text returned by an AI provider into AIEvaluationOutput."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise AIInvalidResponseError()

    candidate = raw_text.strip()
    fence_match = _CODE_FENCE_RE.match(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise AIInvalidResponseError() from exc

    if not isinstance(parsed, dict):
        raise AIInvalidResponseError()

    try:
        return AIEvaluationOutput.model_validate(parsed)
    except ValidationError as exc:
        raise AIInvalidResponseError() from exc


class BaseAIProvider(ABC):
    """Abstract interface allowing new AI providers without changing core domain logic."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Short identifier of the provider (e.g., 'gemini', 'deepseek')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Configured model identifier."""

    @abstractmethod
    async def evaluate_exception(self, payload: AIEvaluationInput) -> AIProviderResult:
        """Call external AI provider and return validated structured recommendation."""

