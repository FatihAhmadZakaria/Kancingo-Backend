"""Authentication, Firebase Admin SDK (Vercel env + local file), and user provisioning tests."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import MagicMock

import firebase_admin
import pytest
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_token_verifier
from app.auth.firebase import (
    FirebaseTokenVerifier,
    build_credential_source,
    initialize_firebase_app,
    normalize_private_key,
)
from app.core.config import DEFAULT_FIREBASE_CREDENTIAL_FILENAME, PROJECT_ROOT, Settings, get_settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    FirebaseInitializationError,
    FirebaseUnavailableError,
)
from app.db.session import get_db_session
from app.main import create_app
from app.models.user import User


def _write_dummy_service_account(path: Path) -> Path:
    payload = {
        "type": "service_account",
        "project_id": "kancingo-unit-test",
        "private_key_id": "dummy_key_id_123",
        "private_key": "-----BEGIN PRIVATE KEY-----\nDUMMY_NOT_REAL_KEY\n-----END PRIVATE KEY-----\n",
        "client_email": "firebase-adminsdk-test@kancingo-unit-test.iam.gserviceaccount.com",
        "client_id": "123456789012345678901",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.mark.asyncio
async def test_valid_token_creates_user_once_and_returns_android_compatible_profile(
    app_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["success"] is True
    data = body["data"]
    assert data["firebase_uid"] == "firebase_uid_user_a"
    assert data["policy_limits"]["max_requested_minutes"] == 30
    assert data["policy_limits"]["max_approved_minutes"] == 15
    assert data["policy_limits"]["evidence_retention_days"] == 0

    second = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer valid-token-user-a"},
    )
    assert second.status_code == 200
    assert second.json()["data"]["id"] == data["id"]

    async with db_session_factory() as session:
        count = (
            await session.execute(
                select(func.count(User.id)).where(User.firebase_uid == "firebase_uid_user_a")
            )
        ).scalar_one()
        assert count == 1


@pytest.mark.asyncio
async def test_missing_malformed_invalid_expired_and_revoked_tokens_return_401(
    app_client: AsyncClient,
) -> None:
    missing = await app_client.get("/api/v1/users/me")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "MISSING_TOKEN"

    malformed = await app_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Token not-bearer"},
    )
    assert malformed.status_code == 401
    assert malformed.json()["error"]["code"] == "INVALID_AUTH_HEADER"

    for token, expected_code in [
        ("bad-token", "INVALID_TOKEN"),
        ("expired-token", "TOKEN_EXPIRED"),
        ("revoked-token", "TOKEN_REVOKED"),
    ]:
        resp = await app_client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401
        assert resp.json()["success"] is False
        assert resp.json()["error"]["code"] == expected_code


@pytest.mark.asyncio
async def test_client_supplied_uid_is_never_trusted(app_client: AsyncClient) -> None:
    resp = await app_client.get(
        "/api/v1/users/me?uid=spoofed&firebase_uid=firebase_uid_user_b",
        headers={
            "Authorization": "Bearer valid-token-user-a",
            "X-Firebase-UID": "firebase_uid_user_b",
            "X-User-ID": "spoofed_id",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["firebase_uid"] == "firebase_uid_user_a"


def test_firebase_env_vars_and_multiline_private_key_normalization() -> None:
    raw = '"-----BEGIN PRIVATE KEY-----\\nLINE1\\nLINE2\\n-----END PRIVATE KEY-----\\n"'
    normalized = normalize_private_key(raw)
    assert normalized == "-----BEGIN PRIVATE KEY-----\nLINE1\nLINE2\n-----END PRIVATE KEY-----\n"

    settings = Settings(
        app_env="test",
        firebase_project_id="kancingo-vercel",
        firebase_client_email="firebase-adminsdk@kancingo-vercel.iam.gserviceaccount.com",
        firebase_private_key=raw,
    )
    source = build_credential_source(settings)
    assert isinstance(source, dict)
    assert source["project_id"] == "kancingo-vercel"
    assert "\nLINE1\n" in source["private_key"]


def test_firebase_service_account_json_env_var_priority() -> None:
    json_payload = json.dumps(
        {
            "type": "service_account",
            "project_id": "kancingo-json-env",
            "client_email": "sa@kancingo-json-env.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\\nABC\\n-----END PRIVATE KEY-----",
        }
    )
    settings = Settings(
        app_env="test",
        firebase_service_account_json=json_payload,
    )
    source = build_credential_source(settings)
    assert isinstance(source, dict)
    assert source["project_id"] == "kancingo-json-env"
    assert "\nABC\n" in source["private_key"]


def test_firebase_local_file_path_resolves_from_project_root_not_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        app_env="test",
        firebase_project_id="",
        firebase_client_email="",
        firebase_private_key="",
        firebase_service_account_json="",
        firebase_service_account_path=f"./{DEFAULT_FIREBASE_CREDENTIAL_FILENAME}",
    )
    assert settings.resolved_firebase_service_account_path == (
        PROJECT_ROOT / DEFAULT_FIREBASE_CREDENTIAL_FILENAME
    ).resolve()


def test_firebase_admin_sdk_initializes_once_and_never_leaks_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cred_file = _write_dummy_service_account(tmp_path / "sa.json")
    fake_app = MagicMock(name="firebase_app")
    init_calls: list[object] = []

    def fake_get_app():
        if not init_calls:
            raise ValueError("No app")
        return fake_app

    monkeypatch.setattr(firebase_admin, "get_app", fake_get_app)
    monkeypatch.setattr(firebase_admin.credentials, "Certificate", lambda arg: MagicMock(arg=arg))
    monkeypatch.setattr(
        firebase_admin,
        "initialize_app",
        lambda cred: (init_calls.append(cred) or fake_app),
    )

    assert initialize_firebase_app(cred_file) is fake_app
    assert initialize_firebase_app(cred_file) is fake_app
    assert len(init_calls) == 1

    # Verify missing & unusable credentials fail cleanly without leaking private key / email
    monkeypatch.setattr(firebase_admin, "get_app", MagicMock(side_effect=ValueError("no app")))
    with pytest.raises(FirebaseInitializationError) as exc_missing:
        initialize_firebase_app(tmp_path / "missing.json")
    assert exc_missing.value.code == "FIREBASE_CREDENTIAL_NOT_FOUND"

    monkeypatch.setattr(
        firebase_admin.credentials,
        "Certificate",
        MagicMock(side_effect=ValueError("Invalid PEM private_key: DUMMY_NOT_REAL_KEY")),
    )
    with caplog.at_level(logging.ERROR):
        with pytest.raises(FirebaseInitializationError) as exc_bad:
            initialize_firebase_app(cred_file)

    assert exc_bad.value.code == "FIREBASE_CREDENTIAL_INVALID"
    assert "DUMMY_NOT_REAL_KEY" not in exc_bad.value.message
    assert "DUMMY_NOT_REAL_KEY" not in caplog.text
    assert "firebase-adminsdk-test@" not in caplog.text


@pytest.mark.asyncio
async def test_firebase_verifier_error_mapping_and_outage_503(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verifier = FirebaseTokenVerifier(test_settings)
    monkeypatch.setattr(verifier, "initialize", MagicMock(return_value=MagicMock()))

    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_auth.UserDisabledError("disabled")),
    )
    with pytest.raises(AuthorizationError) as exc_disabled:
        await verifier.verify_id_token("disabled-jwt")
    assert exc_disabled.value.status_code == 403

    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_exceptions.UnavailableError("down")),
    )
    with pytest.raises(FirebaseUnavailableError) as exc_down:
        await verifier.verify_id_token("any-jwt")
    assert exc_down.value.status_code == 503

    # End-to-end 503 mapping on /api/v1/users/me
    app = create_app(settings_override=test_settings)

    async def override_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_token_verifier] = lambda: verifier

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.get("/api/v1/users/me", headers={"Authorization": "Bearer any"})
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "FIREBASE_UNAVAILABLE"
