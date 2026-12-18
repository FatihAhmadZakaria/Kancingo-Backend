"""Unit tests for Gemini/DeepSeek providers, JSON parsing, retry/timeout, and ExceptionPolicy."""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.base import AIEvaluationInput, AIEvaluationOutput, parse_ai_json_response
from app.ai.factory import create_ai_provider
from app.ai.providers.deepseek import DeepSeekAIProvider
from app.ai.providers.gemini import GeminiAIProvider
from app.core.config import Settings
from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    RateLimitExceededError,
    ValidationAppError,
)
from app.models.exception_request import ExceptionStatus
from app.policies.exception_policy import ExceptionPolicy


def _sample_input() -> AIEvaluationInput:
    return AIEvaluationInput(
        reason="Perlu membuka aplikasi autentikator untuk login portal kampus.",
        requested_minutes=10,
        image_bytes=b"\xff\xd8\xff\xe0fakejpegbytes",
        image_mime_type="image/jpeg",
        system_prompt="Evaluate strictly in JSON.",
    )


def test_parse_ai_json_response_valid_and_invalid_cases() -> None:
    valid_json = json.dumps(
        {
            "recommendation": "approve",
            "confidence": 0.85,
            "suggested_minutes": 5,
            "reason": "Alasan dan bukti terlihat konsisten.",
            "risk_flags": ["minor_blur"],
        }
    )
    parsed = parse_ai_json_response(valid_json)
    assert parsed.recommendation == "approve"
    assert parsed.suggested_minutes == 5
    assert parsed.risk_flags == ["minor_blur"]

    # Reject unknown recommendation
    with pytest.raises(AIInvalidResponseError):
        parse_ai_json_response(
            json.dumps(
                {
                    "recommendation": "unlock_forever",
                    "confidence": 0.9,
                    "suggested_minutes": 5,
                    "reason": "Invalid value",
                    "risk_flags": [],
                }
            )
        )

    # Reject extra unknown keys (extra="forbid")
    with pytest.raises(AIInvalidResponseError):
        parse_ai_json_response(
            json.dumps(
                {
                    "recommendation": "approve",
                    "confidence": 0.9,
                    "suggested_minutes": 5,
                    "reason": "Extra key test",
                    "risk_flags": [],
                    "unlock_command": "bypass_lock",
                }
            )
        )

    # Reject non-JSON text
    with pytest.raises(AIInvalidResponseError):
        parse_ai_json_response("Sorry, I cannot process this.")


@pytest.mark.asyncio
async def test_gemini_provider_success_and_retry_on_timeout(test_settings: Settings) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.headers["x-goog-api-key"] == "dummy-test-key"
        assert "key=" not in str(request.url)
        if attempts == 1:
            raise httpx.ReadTimeout("simulated timeout")
        payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "recommendation": "approve",
                                        "confidence": 0.84,
                                        "suggested_minutes": 5,
                                        "reason": "Konsisten dengan bukti.",
                                        "risk_flags": [],
                                    }
                                )
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 180, "candidatesTokenCount": 42},
        }
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiAIProvider(test_settings, http_client=client)
        result = await provider.evaluate_exception(_sample_input())

    assert attempts == 2
    assert result.provider == "gemini"
    assert result.evaluation.recommendation == "approve"
    assert result.input_tokens == 180
    assert result.output_tokens == 42


@pytest.mark.asyncio
async def test_gemini_provider_exhausted_timeout_raises_unavailable(test_settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("always timing out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiAIProvider(test_settings, http_client=client)
        with pytest.raises(AIProviderUnavailableError) as exc_info:
            await provider.evaluate_exception(_sample_input())

    assert exc_info.value.code == "AI_PROVIDER_TIMEOUT"


@pytest.mark.asyncio
async def test_deepseek_provider_success_and_invalid_json(test_settings: Settings) -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer dummy-deepseek-key"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "recommendation": "manual_review",
                                    "confidence": 0.5,
                                    "suggested_minutes": 5,
                                    "reason": "Perlu tinjauan karena model teks tidak melihat gambar.",
                                    "risk_flags": ["vision_unavailable"],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 35},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        provider = DeepSeekAIProvider(test_settings, http_client=client)
        result = await provider.evaluate_exception(_sample_input())

    assert result.provider == "deepseek"
    assert result.evaluation.recommendation == "manual_review"
    assert result.input_tokens == 120

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_handler)) as client:
        provider = DeepSeekAIProvider(test_settings, http_client=client)
        with pytest.raises(AIInvalidResponseError):
            await provider.evaluate_exception(_sample_input())


def test_ai_provider_factory_selects_configured_provider(test_settings: Settings) -> None:
    gemini = create_ai_provider(test_settings.model_copy(update={"ai_provider": "gemini"}))
    assert gemini.provider_name == "gemini"

    deepseek = create_ai_provider(test_settings.model_copy(update={"ai_provider": "deepseek"}))
    assert deepseek.provider_name == "deepseek"


def test_deterministic_exception_policy_rules(test_settings: Settings) -> None:
    policy = ExceptionPolicy(test_settings)

    # 1. Caps suggested_minutes to policy_max_approved_minutes (15) and requested_minutes
    decision = policy.evaluate_recommendation(
        ai_output=AIEvaluationOutput(
            recommendation="approve",
            confidence=0.95,
            suggested_minutes=60,
            reason="Disarankan 60 menit.",
            risk_flags=[],
        ),
        requested_minutes=20,
        provider="gemini",
        model="gemini-2.5-flash",
    )
    assert decision.final_status == ExceptionStatus.APPROVED
    assert decision.approved_minutes == 15
    assert decision.decision_payload["android_validation_required"] is True

    # 2. Rejects approve recommendation if confidence below threshold
    low_conf = policy.evaluate_recommendation(
        ai_output=AIEvaluationOutput(
            recommendation="approve",
            confidence=0.40,
            suggested_minutes=5,
            reason="Kurang yakin.",
            risk_flags=[],
        ),
        requested_minutes=5,
        provider="gemini",
        model="gemini-2.5-flash",
    )
    assert low_conf.final_status == ExceptionStatus.REJECTED
    assert low_conf.approved_minutes == 0

    # 3. Rejects approve recommendation if blocking risk_flag present
    risky = policy.evaluate_recommendation(
        ai_output=AIEvaluationOutput(
            recommendation="approve",
            confidence=0.99,
            suggested_minutes=5,
            reason="Tampak mencurigakan.",
            risk_flags=["fabricated_evidence"],
        ),
        requested_minutes=5,
        provider="gemini",
        model="gemini-2.5-flash",
    )
    assert risky.final_status == ExceptionStatus.REJECTED
    assert risky.approved_minutes == 0

    # 4. manual_review stays PENDING and grants 0 minutes
    manual = policy.evaluate_recommendation(
        ai_output=AIEvaluationOutput(
            recommendation="manual_review",
            confidence=0.70,
            suggested_minutes=5,
            reason="Butuh review manual.",
            risk_flags=[],
        ),
        requested_minutes=5,
        provider="deepseek",
        model="deepseek-chat",
    )
    assert manual.final_status == ExceptionStatus.PENDING
    assert manual.approved_minutes == 0
    assert manual.requires_manual_review is True

    # 5. Enforces submission limits and hourly/daily frequency caps
    with pytest.raises(ValidationAppError):
        policy.validate_submission(
            reason="ok",
            requested_minutes=5,
            requests_last_hour=0,
            requests_last_day=0,
        )

    with pytest.raises(RateLimitExceededError):
        policy.validate_submission(
            reason="Alasan cukup panjang untuk validasi.",
            requested_minutes=5,
            requests_last_hour=test_settings.policy_max_requests_per_hour,
            requests_last_day=test_settings.policy_max_requests_per_hour,
        )

