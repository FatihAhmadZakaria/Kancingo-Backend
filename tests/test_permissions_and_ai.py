"""Tests for ephemeral AI permission verification, image validation/cleanup, AI providers, and insights."""

from __future__ import annotations

import io
import json

import httpx
import pytest
from httpx import AsyncClient
from PIL import Image

from app.ai.factory import create_ai_provider
from app.ai.image_processor import EphemeralImage, TemporaryImageProcessor
from app.ai.providers.base import (
    AIPermissionEvaluation,
    AIPermissionInput,
    AIPermissionProviderResult,
    BehavioralInsightInput,
    parse_permission_json_response,
)
from app.ai.providers.deepseek import DeepSeekAIProvider
from app.ai.providers.gemini import GeminiAIProvider
from app.core.config import Settings
from app.core.exceptions import (
    AIInvalidResponseError,
    AIProviderUnavailableError,
    AIProviderUnsupportedCapabilityError,
)
from app.policies.permission_policy import PermissionPolicy
from tests.conftest import MockAIProvider, make_test_image_bytes


def _auth_a() -> dict[str, str]:
    return {"Authorization": "Bearer valid-token-user-a"}


def _auth_b() -> dict[str, str]:
    return {"Authorization": "Bearer valid-token-user-b"}


@pytest.mark.asyncio
async def test_permission_verification_strips_exif_never_stores_images_and_is_idempotent(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracked_images: list[EphemeralImage] = []
    original_process = TemporaryImageProcessor.process_upload

    async def spy_process(self, upload):
        img = await original_process(self, upload)
        tracked_images.append(img)
        return img

    monkeypatch.setattr(TemporaryImageProcessor, "process_upload", spy_process)

    raw_with_exif = make_test_image_bytes(fmt="JPEG", include_exif=True)
    assert b"SensitiveGPSCameraModel" in raw_with_exif

    resp = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={
            "reason": "Perlu membuka WhatsApp untuk kode OTP portal akademik.",
            "requested_minutes": "5",
            "client_request_id": "client-perm-001",
            "package_name": "com.whatsapp",
            "app_name": "WhatsApp",
        },
        files={"evidence": ("photo.jpg", raw_with_exif, "image/jpeg")},
    )
    assert resp.status_code == 201
    data = resp.json()["data"]
    assert data["status"] == "approved"
    assert data["client_request_id"] == "client-perm-001"
    assert data["package_name"] == "com.whatsapp"
    assert data["ai_decision"]["approved_minutes"] == 5
    assert data["ai_decision"]["android_validation_required"] is True
    assert "evidence" not in data  # No persistent image reference returned or stored

    # 1. Image sent to AI had EXIF metadata completely stripped
    assert len(mock_ai_provider.permission_calls) == 1
    sent_bytes = mock_ai_provider.permission_calls[0].image_bytes
    assert b"SensitiveGPSCameraModel" not in sent_bytes
    with Image.open(io.BytesIO(sent_bytes)) as sanitized_img:
        assert len(sanitized_img.getexif()) == 0

    # 2. Ephemeral image buffer was deterministically released immediately after verification
    assert len(tracked_images) == 1
    assert tracked_images[0].is_released is True
    with pytest.raises(RuntimeError):
        _ = tracked_images[0].data

    # 3. Removed persistent evidence download endpoint must return 404
    ev_resp = await app_client.get(
        f"/api/v1/exceptions/{data['id']}/evidence",
        headers=_auth_a(),
    )
    assert ev_resp.status_code == 404

    # 4. Retry with same client_request_id returns existing decision without calling AI again
    retry = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={
            "reason": "Perlu membuka WhatsApp untuk kode OTP portal akademik.",
            "requested_minutes": "5",
            "client_request_id": "client-perm-001",
        },
        files={"evidence": ("photo.jpg", raw_with_exif, "image/jpeg")},
    )
    assert retry.status_code == 201
    assert retry.json()["data"]["id"] == data["id"]
    assert len(mock_ai_provider.permission_calls) == 1


@pytest.mark.asyncio
async def test_temporary_image_cleanup_runs_even_when_ai_fails_and_never_auto_approves(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracked_images: list[EphemeralImage] = []
    original_process = TemporaryImageProcessor.process_upload

    async def spy_process(self, upload):
        img = await original_process(self, upload)
        tracked_images.append(img)
        return img

    monkeypatch.setattr(TemporaryImageProcessor, "process_upload", spy_process)

    # 1. Timeout failure
    mock_ai_provider.set_error(
        AIProviderUnavailableError(
            code="AI_PROVIDER_TIMEOUT",
            message="Timeout",
        )
    )
    resp_timeout = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Cek jadwal ujian yang mendadak berubah.", "requested_minutes": "5"},
        files={"evidence": ("p.png", make_test_image_bytes(fmt="PNG"), "image/png")},
    )
    assert resp_timeout.status_code == 503
    assert resp_timeout.json()["error"]["code"] == "AI_PROVIDER_TIMEOUT"
    assert resp_timeout.json()["error"]["details"]["status"] == "failed"
    assert tracked_images[-1].is_released is True

    # 2. Invalid JSON response from AI
    mock_ai_provider.set_error(AIInvalidResponseError())
    resp_invalid = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Cek jadwal ujian yang mendadak berubah.", "requested_minutes": "5"},
        files={"evidence": ("p.webp", make_test_image_bytes(fmt="WEBP"), "image/webp")},
    )
    assert resp_invalid.status_code == 502
    assert resp_invalid.json()["error"]["code"] == "AI_INVALID_RESPONSE"
    assert tracked_images[-1].is_released is True


@pytest.mark.asyncio
async def test_image_validation_rejects_unsupported_corrupted_oversized_and_huge_dimensions(
    app_client: AsyncClient,
    test_settings: Settings,
) -> None:
    # Unsupported format (plain text masquerading as JPEG)
    resp_fake = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Mencoba unggah file teks palsu.", "requested_minutes": "5"},
        files={"evidence": ("fake.jpg", b"not an image payload at all", "image/jpeg")},
    )
    assert resp_fake.status_code == 415

    # Corrupted JPEG magic bytes
    resp_corrupt = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Mencoba unggah JPEG rusak.", "requested_minutes": "5"},
        files={"evidence": ("bad.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg")},
    )
    assert resp_corrupt.status_code == 415

    # Oversized payload (> 4 MB)
    oversized = b"\xff\xd8\xff\xe0" + (b"0" * (test_settings.effective_max_upload_bytes + 128))
    resp_big = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Mencoba unggah file melebihi batas ukuran.", "requested_minutes": "5"},
        files={"evidence": ("huge.jpg", oversized, "image/jpeg")},
    )
    assert resp_big.status_code == 413

    # Oversized dimensions (> max_image_width=2048 in test_settings)
    wide_img = make_test_image_bytes(fmt="PNG", size=(2100, 100))
    resp_dims = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Mencoba unggah gambar berdimensi terlalu lebar.", "requested_minutes": "5"},
        files={"evidence": ("wide.png", wide_img, "image/png")},
    )
    assert resp_dims.status_code == 422
    assert resp_dims.json()["error"]["code"] == "IMAGE_DIMENSIONS_EXCEEDED"


@pytest.mark.asyncio
async def test_ai_rejection_ownership_isolation_and_quota_enforcement(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
    test_settings: Settings,
) -> None:
    mock_ai_provider.set_permission_result(
        AIPermissionProviderResult(
            evaluation=AIPermissionEvaluation(
                recommendation="reject",
                confidence=0.91,
                suggested_minutes=0,
                reason="Bukti tidak mendukung alasan mendesak.",
                risk_flags=["unrelated_image"],
            ),
            provider="gemini",
            model="gemini-2.5-flash",
            input_tokens=150,
            output_tokens=30,
        )
    )

    resp = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Ingin melihat feed media sosial sebentar.", "requested_minutes": "10"},
        files={"evidence": ("ev.png", make_test_image_bytes(fmt="PNG"), "image/png")},
    )
    assert resp.status_code == 201
    req_id = resp.json()["data"]["id"]
    assert resp.json()["data"]["status"] == "rejected"
    assert resp.json()["data"]["ai_decision"]["approved_minutes"] == 0

    # User B cannot access or delete User A's permission history
    assert (await app_client.get(f"/api/v1/permissions/{req_id}", headers=_auth_b())).status_code == 403
    assert (await app_client.delete(f"/api/v1/permissions/{req_id}", headers=_auth_b())).status_code == 403

    # User A can list and delete their own record
    listed = await app_client.get("/api/v1/permissions?status=rejected", headers=_auth_a())
    assert listed.status_code == 200
    assert listed.json()["data"]["pagination"]["total"] == 1

    deleted = await app_client.delete(f"/api/v1/permissions/{req_id}", headers=_auth_a())
    assert deleted.status_code == 200


@pytest.mark.asyncio
async def test_deepseek_rejects_image_verification_without_vision_and_supports_behavioral_insight(
    test_settings: Settings,
) -> None:
    # 1. DeepSeek with supports_vision=False MUST reject image verification explicitly
    deepseek = DeepSeekAIProvider(test_settings)
    assert deepseek.supports_vision is False
    with pytest.raises(AIProviderUnsupportedCapabilityError) as exc_info:
        await deepseek.evaluate_permission(
            AIPermissionInput(
                reason="Butuh OTP bank",
                requested_minutes=5,
                image_bytes=make_test_image_bytes(fmt="PNG"),
                image_mime_type="image/png",
                system_prompt="Return JSON",
            )
        )
    assert exc_info.value.code == "AI_VISION_NOT_SUPPORTED"

    # 2. DeepSeek works cleanly for text-only behavioral insight
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "Penggunaan terkendali dengan tren membaik.",
                                    "observed_patterns": ["Streak fokus meningkat 5 hari."],
                                    "practical_recommendations": ["Pertahankan mode medium."],
                                    "encouragement": "Teruskan kebiasaan baikmu!",
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 48},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ds_provider = DeepSeekAIProvider(test_settings, http_client=client)
        result = await ds_provider.generate_behavioral_insight(
            BehavioralInsightInput(
                aggregated_summary={"period_days": 7, "current_level": 4},
                system_prompt="Return JSON",
            )
        )
        assert result.provider == "deepseek"
        assert result.insight.summary.startswith("Penggunaan terkendali")
        assert result.input_tokens == 120


@pytest.mark.asyncio
async def test_gemini_provider_multimodal_retry_and_behavioral_insight_endpoint(
    app_client: AsyncClient,
    mock_insight_provider: MockAIProvider,
    test_settings: Settings,
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("temporary timeout")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "recommendation": "approve",
                                            "confidence": 0.9,
                                            "suggested_minutes": 5,
                                            "reason": "Konsisten",
                                            "risk_flags": [],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 180, "candidatesTokenCount": 35},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gemini = GeminiAIProvider(test_settings, http_client=client)
        res = await gemini.evaluate_permission(
            AIPermissionInput(
                reason="Perlu OTP",
                requested_minutes=5,
                image_bytes=make_test_image_bytes(fmt="JPEG"),
                image_mime_type="image/jpeg",
                system_prompt="Return JSON",
            )
        )
        assert attempts == 2
        assert res.evaluation.recommendation == "approve"

    # Test POST /api/v1/ai/behavioral-insight rejects PII/extra fields and returns advisory insight
    bad_pii = await app_client.post(
        "/api/v1/ai/behavioral-insight",
        headers=_auth_a(),
        json={
            "period_days": 7,
            "protection_mode": "balanced",
            "current_level": 4,
            "average_daily_screen_minutes": 95,
            "average_controlled_apps_minutes": 35,
            "email": "should_be_rejected@example.com",
        },
    )
    assert bad_pii.status_code == 422

    ok_insight = await app_client.post(
        "/api/v1/ai/behavioral-insight",
        headers=_auth_a(),
        json={
            "period_days": 7,
            "protection_mode": "balanced",
            "current_level": 4,
            "focus_streak_days": 5,
            "average_daily_screen_minutes": 95,
            "average_controlled_apps_minutes": 35,
            "daily_time_bank_minutes": 60,
            "compliant_days": 6,
            "evaluated_days": 7,
            "permission_requests_count": 1,
            "emergency_unlock_count": 0,
            "violation_count": 0,
            "mode_changes_count": 1,
        },
    )
    assert ok_insight.status_code == 200
    payload = ok_insight.json()["data"]
    assert payload["advisory_only"] is True
    assert payload["provider"] == "deepseek"
    assert len(payload["practical_recommendations"]) >= 1

    # Check AI status endpoint reports vision capability without exposing keys
    status_resp = await app_client.get("/api/v1/ai/status", headers=_auth_a())
    assert status_resp.status_code == 200
    assert status_resp.json()["data"]["supports_vision"] is True
    assert status_resp.json()["data"]["insight_provider"] == "deepseek"
    assert "api_key" not in json.dumps(status_resp.json()).lower()


def test_deterministic_permission_policy_and_factory(test_settings: Settings) -> None:
    policy = PermissionPolicy(test_settings)

    # Capped duration
    decision = policy.evaluate_recommendation(
        ai_output=parse_permission_json_response(
            json.dumps(
                {
                    "recommendation": "approve",
                    "confidence": 0.9,
                    "suggested_minutes": 25,
                    "reason": "Sah",
                    "risk_flags": [],
                }
            )
        ),
        requested_minutes=20,
        provider="gemini",
        model="gemini-2.5-flash",
    )
    assert decision.final_status.value == "approved"
    assert decision.approved_minutes == 15

    # Blocking risk flag overrides approve -> rejected
    blocked = policy.evaluate_recommendation(
        ai_output=AIPermissionEvaluation(
            recommendation="approve",
            confidence=0.95,
            suggested_minutes=10,
            reason="Tampak sah",
            risk_flags=["prompt_injection"],
        ),
        requested_minutes=10,
        provider="gemini",
        model="gemini-2.5-flash",
    )
    assert blocked.final_status.value == "rejected"
    assert blocked.approved_minutes == 0

    assert isinstance(create_ai_provider(test_settings), GeminiAIProvider)
    assert isinstance(
        create_ai_provider(test_settings, provider_override="deepseek"),
        DeepSeekAIProvider,
    )


@pytest.mark.asyncio
async def test_db_backed_hourly_quota_returns_429_and_legacy_alias_works(
    app_client: AsyncClient,
    test_settings: Settings,
) -> None:
    test_settings.policy_max_requests_per_hour = 1
    img = make_test_image_bytes(fmt="PNG")

    first = await app_client.post(
        "/api/v1/exceptions",
        headers=_auth_a(),
        data={"reason": "Permintaan pertama via legacy alias.", "requested_minutes": "5"},
        files={"evidence": ("p1.png", img, "image/png")},
    )
    assert first.status_code == 201

    second = await app_client.post(
        "/api/v1/permissions/verify",
        headers=_auth_a(),
        data={"reason": "Permintaan kedua melampaui kuota per jam.", "requested_minutes": "5"},
        files={"evidence": ("p2.png", img, "image/png")},
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "HOURLY_QUOTA_EXCEEDED"
    assert "Retry-After" in second.headers

