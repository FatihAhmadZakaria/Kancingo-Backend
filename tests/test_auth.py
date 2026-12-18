"""Tests for Firebase token verification, error handling, and user isolation."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_firebase_auth_success_and_user_provisioning(app_client: AsyncClient) -> None:
    resp = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["firebase_uid"] == "firebase_uid_user_a"
    assert body["data"]["policy_limits"]["max_approved_minutes"] == 15

    # Second call returns the exact same backend user ID (idempotent)
    resp_second = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert resp_second.status_code == 200
    assert resp_second.json()["data"]["id"] == body["data"]["id"]


@pytest.mark.asyncio
async def test_firebase_auth_missing_and_malformed_header(app_client: AsyncClient) -> None:
    missing = await app_client.get("/api/v1/users/me")
    assert missing.status_code == 401
    assert missing.json()["success"] is False
    assert missing.json()["error"]["code"] == "MISSING_TOKEN"

    malformed = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Basic abc123"},
    )
    assert malformed.status_code == 401
    assert malformed.json()["error"]["code"] == "INVALID_AUTH_HEADER"


@pytest.mark.asyncio
async def test_firebase_auth_invalid_expired_and_revoked_tokens(app_client: AsyncClient) -> None:
    invalid = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer completely-bogus-token"},
    )
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "INVALID_TOKEN"

    expired = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer expired-token"},
    )
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "TOKEN_EXPIRED"

    revoked = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer revoked-token"},
    )
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] == "TOKEN_REVOKED"

