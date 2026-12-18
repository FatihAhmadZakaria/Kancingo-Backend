"""Comprehensive unit tests for Firebase Admin SDK initialization, path resolution, and auth security."""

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

from app.auth.dependencies import get_token_verifier
from app.auth.firebase import FirebaseTokenVerifier, initialize_firebase_app
from app.core.config import DEFAULT_FIREBASE_CREDENTIAL_FILENAME, PROJECT_ROOT, Settings, get_settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    FirebaseInitializationError,
    FirebaseUnavailableError,
)
from app.core.logging import JsonFormatter
from app.database.session import get_db_session
from app.main import create_app
from app.models.user import User
from tests.conftest import make_test_image_bytes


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


def test_firebase_credential_path_resolves_from_project_root_not_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Change terminal working directory to an unrelated temp folder
    monkeypatch.chdir(tmp_path)

    settings_default = Settings(
        app_env="test",
        firebase_service_account_path=f"./{DEFAULT_FIREBASE_CREDENTIAL_FILENAME}",
    )
    assert settings_default.resolved_firebase_service_account_path == (
        PROJECT_ROOT / DEFAULT_FIREBASE_CREDENTIAL_FILENAME
    ).resolve()
    assert settings_default.resolved_firebase_service_account_path.is_absolute()

    abs_secret = (tmp_path / "secrets" / DEFAULT_FIREBASE_CREDENTIAL_FILENAME).resolve()
    settings_docker = Settings(
        app_env="test",
        firebase_service_account_path=str(abs_secret),
    )
    assert settings_docker.resolved_firebase_service_account_path == abs_secret


def test_firebase_admin_sdk_initializes_once_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cred_file = _write_dummy_service_account(tmp_path / "sa.json")
    fake_app = MagicMock(name="firebase_app")
    init_calls: list[object] = []

    def fake_get_app():
        if not init_calls:
            raise ValueError("The default Firebase app does not exist.")
        return fake_app

    def fake_certificate(path_str: str):
        assert Path(path_str) == cred_file
        return MagicMock(name="credential")

    def fake_initialize_app(cred):
        init_calls.append(cred)
        return fake_app

    monkeypatch.setattr(firebase_admin, "get_app", fake_get_app)
    monkeypatch.setattr(firebase_admin.credentials, "Certificate", fake_certificate)
    monkeypatch.setattr(firebase_admin, "initialize_app", fake_initialize_app)

    app_first = initialize_firebase_app(cred_file)
    app_second = initialize_firebase_app(cred_file)

    assert app_first is fake_app
    assert app_second is fake_app
    assert len(init_calls) == 1


def test_firebase_init_fails_when_credential_file_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(firebase_admin, "get_app", MagicMock(side_effect=ValueError("no app")))

    missing_file = tmp_path / "does-not-exist.json"
    with pytest.raises(FirebaseInitializationError) as exc_info:
        initialize_firebase_app(missing_file)

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "FIREBASE_CREDENTIAL_NOT_FOUND"


def test_firebase_init_fails_on_invalid_json_or_unusable_credential_without_leaking_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(firebase_admin, "get_app", MagicMock(side_effect=ValueError("no app")))

    # 1. Malformed JSON
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(FirebaseInitializationError) as exc_bad:
        initialize_firebase_app(bad_json)
    assert exc_bad.value.code == "FIREBASE_CREDENTIAL_INVALID"

    # 2. Valid JSON but wrong type / missing required fields
    wrong_type = tmp_path / "wrong.json"
    wrong_type.write_text(json.dumps({"type": "authorized_user"}), encoding="utf-8")
    with pytest.raises(FirebaseInitializationError) as exc_wrong:
        initialize_firebase_app(wrong_type)
    assert exc_wrong.value.code == "FIREBASE_CREDENTIAL_INVALID"

    # 3. Structurally valid JSON but Certificate() rejects unusable private key
    unusable = _write_dummy_service_account(tmp_path / "unusable.json")
    monkeypatch.setattr(
        firebase_admin.credentials,
        "Certificate",
        MagicMock(side_effect=ValueError("Invalid PEM private_key: DUMMY_NOT_REAL_KEY")),
    )
    with caplog.at_level(logging.ERROR):
        with pytest.raises(FirebaseInitializationError) as exc_unusable:
            initialize_firebase_app(unusable)

    assert exc_unusable.value.code == "FIREBASE_CREDENTIAL_INVALID"
    assert "DUMMY_NOT_REAL_KEY" not in exc_unusable.value.message
    assert "firebase-adminsdk-test@" not in exc_unusable.value.message
    assert "DUMMY_NOT_REAL_KEY" not in caplog.text
    assert "firebase-adminsdk-test@" not in caplog.text


@pytest.mark.asyncio
async def test_verifier_maps_firebase_success_invalid_disabled_and_outage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cred_file = _write_dummy_service_account(tmp_path / "sa.json")
    settings = Settings(app_env="test", firebase_service_account_path=str(cred_file))
    verifier = FirebaseTokenVerifier(settings)
    fake_app = MagicMock(name="firebase_app")
    monkeypatch.setattr(verifier, "initialize", MagicMock(return_value=fake_app))

    # 1. Valid token -> extracts UID from verified token
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(return_value={"uid": "verified_uid_999", "email": "u@example.com", "email_verified": True}),
    )
    verified = await verifier.verify_id_token("valid-firebase-jwt")
    assert verified.uid == "verified_uid_999"
    assert verified.email_verified is True

    # 2. Invalid token -> 401
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_auth.InvalidIdTokenError("bad signature")),
    )
    with pytest.raises(AuthenticationError) as exc_inv:
        await verifier.verify_id_token("bad-jwt")
    assert exc_inv.value.status_code == 401
    assert exc_inv.value.code == "INVALID_TOKEN"

    # 3. Disabled user -> 403
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_auth.UserDisabledError("disabled")),
    )
    with pytest.raises(AuthorizationError) as exc_dis:
        await verifier.verify_id_token("disabled-user-jwt")
    assert exc_dis.value.status_code == 403
    assert exc_dis.value.code == "USER_DISABLED"

    # 4. Firebase service unavailable / certificate fetch outage -> 503
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_auth.CertificateFetchError("network error", cause=None)),
    )
    with pytest.raises(FirebaseUnavailableError) as exc_cert:
        await verifier.verify_id_token("any-jwt")
    assert exc_cert.value.status_code == 503
    assert exc_cert.value.code == "FIREBASE_UNAVAILABLE"

    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        MagicMock(side_effect=firebase_exceptions.UnavailableError("service down")),
    )
    with pytest.raises(FirebaseUnavailableError) as exc_down:
        await verifier.verify_id_token("any-jwt")
    assert exc_down.value.status_code == 503
    assert exc_down.value.code == "FIREBASE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_uid_always_derived_from_verified_token_not_client_input_and_no_duplicates(
    app_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Client attempts to spoof another user's UID via query params, custom headers, and multipart fields
    me_resp = await app_client.get(
        "/api/v1/users/me?uid=spoofed_uid&firebase_uid=firebase_uid_user_b&user_id=00000000-0000-0000-0000-000000000000",
        headers={
            "Authorization": "Bearer valid-token-user-a",
            "X-Firebase-UID": "firebase_uid_user_b",
            "X-User-ID": "spoofed_id",
        },
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["firebase_uid"] == "firebase_uid_user_a"

    # Submit an exception request while trying to inject spoofed user_id / firebase_uid form fields
    img_bytes = make_test_image_bytes(fmt="PNG")
    create_resp = await app_client.post(
        "/api/v1/exceptions",
        headers={
            "Authorization": "Bearer valid-token-user-a",
            "X-Firebase-UID": "firebase_uid_user_b",
        },
        data={
            "reason": "Permintaan resmi dengan percobaan spoofing UID.",
            "requested_minutes": "5",
            "firebase_uid": "firebase_uid_user_b",
            "user_id": "firebase_uid_user_b",
        },
        files={"evidence": ("proof.png", img_bytes, "image/png")},
    )
    assert create_resp.status_code == 201
    created_id = create_resp.json()["data"]["id"]

    # Confirm the created request belongs to User A (User B is strictly forbidden -> 403)
    user_b_resp = await app_client.get(
        f"/api/v1/exceptions/{created_id}",
        headers={"Authorization": "Bearer valid-token-user-b"},
    )
    assert user_b_resp.status_code == 403

    # Confirm no duplicate User record exists for firebase_uid_user_a
    async with db_session_factory() as session:
        count = (
            await session.execute(
                select(func.count(User.id)).where(User.firebase_uid == "firebase_uid_user_a")
            )
        ).scalar_one()
        assert count == 1


@pytest.mark.asyncio
async def test_api_returns_503_when_firebase_is_unavailable(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    class FailingFirebaseVerifier:
        async def verify_id_token(self, id_token: str):
            raise FirebaseUnavailableError()

    app = create_app(settings_override=test_settings)

    async def override_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_token_verifier] = lambda: FailingFirebaseVerifier()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(
            "/api/v1/users/me",
            headers={"Authorization": "Bearer some-token"},
        )
        assert resp.status_code == 503
        body = resp.json()
        assert body["success"] is False
        assert body["error"]["code"] == "FIREBASE_UNAVAILABLE"


def test_json_logger_redacts_service_account_pem_and_client_email() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="kancingo.firebase",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed key -----BEGIN PRIVATE KEY-----\nSECRETKEYDATA\n-----END PRIVATE KEY-----",
        args=(),
        exc_info=None,
    )
    record.client_email = "firebase-adminsdk@kancingo.iam.gserviceaccount.com"
    record.private_key = "secret-key-content"

    formatted = formatter.format(record)
    parsed = json.loads(formatted)
    assert "SECRETKEYDATA" not in formatted
    assert "firebase-adminsdk@kancingo.iam.gserviceaccount.com" not in formatted
    assert parsed["client_email"] == "[REDACTED]"
    assert parsed["private_key"] == "[REDACTED]"
