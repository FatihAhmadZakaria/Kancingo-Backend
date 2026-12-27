"""Provider-independent AI interfaces, strict typed schemas, and JSON response parsers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.exceptions import AIInvalidResponseError

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class AIPermissionEvaluation(BaseModel):
    """Strict structured recommendation schema required from multimodal permission AI."""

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


class BehavioralInsightOutput(BaseModel):
    """Strict structured output schema for AI behavioral insights (advisory only)."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=1200)
    observed_patterns: list[str] = Field(default_factory=list, max_length=5)
    practical_recommendations: list[str] = Field(default_factory=list, max_length=5)
    encouragement: str = Field(min_length=1, max_length=500)

    @field_validator("summary", "encouragement")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("text field must not be empty")
        return stripped

    @field_validator("observed_patterns", "practical_recommendations")
    @classmethod
    def _clean_items(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("list entries must be strings")
            text = item.strip()
            if text:
                cleaned.append(text[:300])
        return cleaned


@dataclass(frozen=True, slots=True)
class AIPermissionInput:
    """Ephemeral input forwarded to a multimodal AI provider for permission verification."""

    reason: str
    requested_minutes: int
    image_bytes: bytes
    image_mime_type: str
    system_prompt: str


@dataclass(frozen=True, slots=True)
class AIPermissionProviderResult:
    """Validated permission recommendation combined with token usage telemetry."""

    evaluation: AIPermissionEvaluation
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class BehavioralInsightInput:
    """Aggregated, non-PII behavioral summary forwarded to a text AI provider."""

    aggregated_summary: dict[str, Any]
    system_prompt: str


@dataclass(frozen=True, slots=True)
class BehavioralInsightProviderResult:
    """Validated behavioral insight combined with token usage telemetry."""

    insight: BehavioralInsightOutput
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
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
    return parsed


def parse_permission_json_response(raw_text: str) -> AIPermissionEvaluation:
    """Parse and validate raw text returned by an AI provider into AIPermissionEvaluation."""
    parsed = _extract_json_dict(raw_text)
    try:
        return AIPermissionEvaluation.model_validate(parsed)
    except ValidationError as exc:
        raise AIInvalidResponseError() from exc


def parse_behavioral_insight_json_response(raw_text: str) -> BehavioralInsightOutput:
    """Parse and validate raw text returned by an AI provider into BehavioralInsightOutput."""
    parsed = _extract_json_dict(raw_text)
    try:
        return BehavioralInsightOutput.model_validate(parsed)
    except ValidationError as exc:
        raise AIInvalidResponseError() from exc


class BaseAIProvider(ABC):
    """Abstract provider contract decoupled from FastAPI routes and business rules."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Short identifier of the provider (e.g., 'gemini', 'deepseek')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Configured model identifier."""

    @property
    @abstractmethod
    def supports_vision(self) -> bool:
        """Whether the configured provider/model explicitly supports multimodal image input."""

    @abstractmethod
    async def evaluate_permission(self, payload: AIPermissionInput) -> AIPermissionProviderResult:
        """Evaluate an ephemeral permission image + reason and return structured recommendation."""

    @abstractmethod
    async def generate_behavioral_insight(
        self,
        payload: BehavioralInsightInput,
    ) -> BehavioralInsightProviderResult:
        """Generate structured behavioral insights from aggregated non-PII behavioral summaries."""
