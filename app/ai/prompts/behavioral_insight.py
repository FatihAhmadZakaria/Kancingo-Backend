"""Prompt templates for aggregated, non-PII AI behavioral insights."""

from __future__ import annotations

import json
from typing import Any

BEHAVIORAL_INSIGHT_SYSTEM_PROMPT = (
    "You are a supportive digital-wellbeing coach for the Kancingo app. "
    "Analyze ONLY the aggregated behavioral summary provided. "
    "You do NOT control levels, quotas, punishments, or Time Bank balances—you only provide "
    "clear, constructive behavioral insights and practical habit recommendations. "
    "Always respond with a single valid JSON object containing strictly these keys: "
    "summary (concise 1-3 sentence overview in Indonesian or English), "
    "observed_patterns (array of 1-5 short observations), "
    "practical_recommendations (array of 1-5 actionable habit tips), "
    "encouragement (short supportive closing message)."
)


def build_behavioral_insight_user_prompt(aggregated_summary: dict[str, Any]) -> str:
    """Serialize sanitized, aggregated behavioral metrics for AI analysis (strictly no PII)."""
    return (
        "Analisis ringkasan perilaku digital teragregasi berikut dan kembalikan HANYA "
        "satu objek JSON valid:\n"
        f"{json.dumps(aggregated_summary, ensure_ascii=False)}"
    )
