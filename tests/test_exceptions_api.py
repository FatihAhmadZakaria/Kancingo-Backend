"""Integration tests for /api/v1/exceptions endpoints, ownership, pagination, uploads, and AI outcomes."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.base import AIEvaluationOutput, AIProviderResult
from app.core.exceptions import AIInvalidResponseError, AIProviderUnavailableError
from app.models.exception_request import ExceptionRequest, ExceptionStatus
from tests.conftest import MockAIProvider, make_test_image_bytes


@pytest.mark.asyncio
async def test_create_exception_request_success_and_ai_usage_logged(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
) -> None:
    img_bytes = make_test_image_bytes(fmt="JPEG", include_exif=True)
    resp = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={
            "reason": "Perlu membuka WhatsApp sebentar untuk kode OTP kampus.",
            "requested_minutes": "5",
        },
        files={"evidence": ("../secret/photo.jpg", img_bytes, "image/jpeg")},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["success"] is True
    data = body["data"]
    assert data["status"] == "approved"
    assert data["ai_decision"]["recommendation"] == "approve"
    assert data["ai_decision"]["approved_minutes"] == 5
    assert data["ai_decision"]["android_validation_required"] is True
    # Original filename must be sanitized and internal storage_filename must never be exposed
    assert data["evidence"]["original_filename"] == "photo.jpg"
    assert "storage_filename" not in data["evidence"]
    assert len(mock_ai_provider.calls) == 1

    # Verify AI usage log recorded cleanly
    usage_resp = await app_client.get(
        "/api/v1/ai/usage",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert usage_resp.status_code == 200
    usage_items = usage_resp.json()["data"]["items"]
    assert len(usage_items) == 1
    assert usage_items[0]["provider"] == "gemini"
    assert usage_items[0]["status"] == "success"
    assert usage_items[0]["input_tokens"] == 210
    assert usage_items[0]["output_tokens"] == 45
    assert usage_items[0]["estimated_cost"] is not None


@pytest.mark.asyncio
async def test_upload_invalid_file_and_oversized_file_rejected(
    app_client: AsyncClient,
    test_settings,
) -> None:
    # 1. Executable / non-image file rejected with 415
    fake_exe = b"MZ\x90\x00\x03\x00\x00\x00This is an executable, not an image"
    resp_invalid = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Mencoba unggah file bukan gambar.", "requested_minutes": "5"},
        files={"evidence": ("malware.exe", fake_exe, "image/jpeg")},
    )
    assert resp_invalid.status_code == 415
    assert resp_invalid.json()["success"] is False
    assert resp_invalid.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    # 2. Oversized upload rejected with 413
    oversized = b"\xff\xd8\xff" + (b"\x00" * (test_settings.max_upload_size + 100))
    resp_large = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Unggah file terlalu besar.", "requested_minutes": "5"},
        files={"evidence": ("huge.jpg", oversized, "image/jpeg")},
    )
    assert resp_large.status_code == 413
    assert resp_large.json()["error"]["code"] == "FILE_TOO_LARGE"


@pytest.mark.asyncio
async def test_ai_timeout_marks_request_failed_and_never_auto_approves(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
) -> None:
    mock_ai_provider.set_error(
        AIProviderUnavailableError(
            code="AI_PROVIDER_TIMEOUT",
            message="Layanan evaluasi AI melebihi batas waktu. Silakan coba kembali.",
        )
    )
    img_bytes = make_test_image_bytes(fmt="PNG")
    resp = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Butuh buka aplikasi bank untuk transfer darurat.", "requested_minutes": "5"},
        files={"evidence": ("proof.png", img_bytes, "image/png")},
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "AI_PROVIDER_TIMEOUT"
    request_id = body["error"]["details"]["request_id"]
    assert body["error"]["details"]["status"] == "failed"

    # Confirm persisted status is FAILED, never APPROVED
    detail = await app_client.get(
        f"/api/v1/exceptions/{request_id}",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "failed"
    assert detail.json()["data"]["ai_decision"] is None


@pytest.mark.asyncio
async def test_ai_invalid_json_marks_request_failed(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
) -> None:
    mock_ai_provider.set_error(AIInvalidResponseError())
    img_bytes = make_test_image_bytes(fmt="WEBP")
    resp = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Perlu akses email kerja mendesak.", "requested_minutes": "10"},
        files={"evidence": ("proof.webp", img_bytes, "image/webp")},
    )
    assert resp.status_code == 502
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "AI_INVALID_RESPONSE"
    request_id = body["error"]["details"]["request_id"]

    detail = await app_client.get(
        f"/api/v1/exceptions/{request_id}",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "failed"


@pytest.mark.asyncio
async def test_ownership_enforcement_and_evidence_access_control(
    app_client: AsyncClient,
) -> None:
    img_bytes = make_test_image_bytes(fmt="JPEG", include_exif=True)
    create_resp = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Perlu membuka kalender rapat klien.", "requested_minutes": "5"},
        files={"evidence": ("meeting.jpg", img_bytes, "image/jpeg")},
    )
    assert create_resp.status_code == 201
    request_id = create_resp.json()["data"]["id"]

    # Owner can view detail and download private evidence
    owner_evidence = await app_client.get(
        f"/api/v1/exceptions/{request_id}/evidence",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert owner_evidence.status_code == 200
    assert owner_evidence.headers["content-type"] == "image/jpeg"
    assert "private" in owner_evidence.headers["cache-control"]
    assert b"SensitiveGPSCameraModel" not in owner_evidence.content

    # Unauthenticated caller rejected with 401
    anon_evidence = await app_client.get(f"/api/v1/exceptions/{request_id}/evidence")
    assert anon_evidence.status_code == 401

    # Different authenticated user (User B) cannot read detail, evidence, or delete User A's request
    other_detail = await app_client.get(
        f"/api/v1/exceptions/{request_id}",
        headers={"Authorization": "Bearer valid-token-user-b"},
    )
    assert other_detail.status_code == 403

    other_evidence = await app_client.get(
        f"/api/v1/exceptions/{request_id}/evidence",
        headers={"Authorization": "Bearer valid-token-user-b"},
    )
    assert other_evidence.status_code == 403

    other_delete = await app_client.delete(
        f"/api/v1/exceptions/{request_id}",
        headers={"Authorization": "Bearer valid-token-user-b"},
    )
    assert other_delete.status_code == 403


@pytest.mark.asyncio
async def test_pagination_filtering_sorting_and_delete_processing_guard(
    app_client: AsyncClient,
    mock_ai_provider: MockAIProvider,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    img_bytes = make_test_image_bytes(fmt="PNG")

    # Create 2 approved requests and 1 rejected request for User A
    created_ids: list[str] = []
    for idx in range(2):
        r = await app_client.post(
            "/api/v1/exceptions",
            headers={"Authorization": "Bearer valid-token-user-a"},
            data={"reason": f"Alasan sah nomor {idx + 1} untuk tugas kuliah.", "requested_minutes": "5"},
            files={"evidence": (f"p{idx}.png", img_bytes, "image/png")},
        )
        assert r.status_code == 201
        created_ids.append(r.json()["data"]["id"])

    mock_ai_provider.set_result(
        AIProviderResult(
            evaluation=AIEvaluationOutput(
                recommendation="reject",
                confidence=0.91,
                suggested_minutes=0,
                reason="Bukti tidak sesuai dengan alasan.",
                risk_flags=["unrelated_image"],
            ),
            provider="gemini",
            model="gemini-2.5-flash",
            input_tokens=100,
            output_tokens=30,
        )
    )
    r_rej = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Ingin menonton video hiburan sebentar saja.", "requested_minutes": "10"},
        files={"evidence": ("rej.png", img_bytes, "image/png")},
    )
    assert r_rej.status_code == 201
    assert r_rej.json()["data"]["status"] == "rejected"
    rejected_id = r_rej.json()["data"]["id"]

    # Pagination page 1
    page1 = await app_client.get(
        "/api/v1/exceptions?limit=2&offset=0&sort_order=desc",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert page1.status_code == 200
    p1_data = page1.json()["data"]
    assert len(p1_data["items"]) == 2
    assert p1_data["pagination"]["total"] == 3
    assert p1_data["pagination"]["has_more"] is True

    # Pagination page 2
    page2 = await app_client.get(
        "/api/v1/exceptions?limit=2&offset=2&sort_order=desc",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert page2.status_code == 200
    assert len(page2.json()["data"]["items"]) == 1
    assert page2.json()["data"]["pagination"]["has_more"] is False

    # Filter by status=rejected
    filtered = await app_client.get(
        "/api/v1/exceptions?status=rejected",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert filtered.status_code == 200
    assert filtered.json()["data"]["pagination"]["total"] == 1
    assert filtered.json()["data"]["items"][0]["id"] == rejected_id

    # User B sees 0 items (strict user isolation)
    user_b_list = await app_client.get(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-b"},
    )
    assert user_b_list.status_code == 200
    assert user_b_list.json()["data"]["pagination"]["total"] == 0

    # Mark one request as PROCESSING and verify DELETE returns 409 Conflict
    processing_uuid = uuid.UUID(created_ids[0])
    async with db_session_factory() as session:
        row = await session.get(ExceptionRequest, processing_uuid)
        assert row is not None
        row.status = ExceptionStatus.PROCESSING
        await session.commit()

    del_conflict = await app_client.delete(
        f"/api/v1/exceptions/{created_ids[0]}",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert del_conflict.status_code == 409
    assert del_conflict.json()["error"]["code"] == "REQUEST_IN_PROCESSING"

    # Deleting a non-processing request succeeds
    del_ok = await app_client.delete(
        f"/api/v1/exceptions/{rejected_id}",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert del_ok.status_code == 200
    assert del_ok.json()["success"] is True

