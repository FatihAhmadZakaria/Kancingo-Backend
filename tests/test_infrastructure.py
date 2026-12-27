"""Infrastructure tests: health probes, DB failures, Vercel URLs, logging redaction, and migrations."""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings
from app.core.logging import JsonFormatter
from app.db.session import get_db_session, normalize_async_database_url
from app.main import create_app


@pytest.mark.asyncio
async def test_liveness_and_readiness_endpoints_succeed_even_without_ai_keys(
    app_client: AsyncClient,
) -> None:
    for live_path in ("/health/live", "/api/v1/health"):
        resp = await app_client.get(live_path)
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        assert resp.json()["data"]["status"] == "ok"
        assert "X-Request-ID" in resp.headers
        assert resp.headers["X-Content-Type-Options"] == "nosniff"

    for ready_path in ("/health/ready", "/api/v1/health/ready"):
        resp = await app_client.get(ready_path)
        assert resp.status_code == 200
        assert resp.json()["data"]["status"] == "ready"
        assert resp.json()["data"]["database"] == "connected"


@pytest.mark.asyncio
async def test_readiness_returns_503_when_database_fails(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)

    class BrokenSession:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("Database connection refused")

    async def broken_db():
        yield BrokenSession()

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db_session] = broken_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        live = await client.get("/health/live")
        assert live.status_code == 200  # Liveness remains healthy even if DB is down

        ready = await client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["success"] is False
        assert ready.json()["error"]["code"] == "DATABASE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_production_config_guards_and_disabled_docs(tmp_path: Path) -> None:
    # 1. Production rejects weak secret key
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(
            app_env="production",
            secret_key="change_me",
            firebase_project_id="p",
            firebase_client_email="e@p.iam.gserviceaccount.com",
            firebase_private_key="-----BEGIN PRIVATE KEY-----\nX\n-----END PRIVATE KEY-----",
        ).validate_startup()

    # 2. Production rejects wildcard CORS
    with pytest.raises(ValueError, match="CORS"):
        Settings(
            app_env="production",
            secret_key="a" * 40,
            cors_origins="*",
            firebase_project_id="p",
            firebase_client_email="e@p.iam.gserviceaccount.com",
            firebase_private_key="-----BEGIN PRIVATE KEY-----\nX\n-----END PRIVATE KEY-----",
        ).validate_startup()

    # 3. Production rejects missing Firebase credentials
    with pytest.raises(ValueError, match="Firebase"):
        Settings(
            app_env="production",
            secret_key="a" * 40,
            firebase_project_id="",
            firebase_client_email="",
            firebase_private_key="",
            firebase_service_account_json="",
            firebase_service_account_path=str(tmp_path / "nonexistent.json"),
        ).validate_startup()

    # 4. Production succeeds WITHOUT AI API keys (AI is optional; core user sync must stay ready)
    prod_settings = Settings(
        app_env="production",
        debug=False,
        secret_key="b" * 40,
        database_url="sqlite+aiosqlite:///:memory:",
        cors_origins="https://api.kancingo.example.com",
        firebase_project_id="kancingo-prod",
        firebase_client_email="sa@kancingo-prod.iam.gserviceaccount.com",
        firebase_private_key="-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----",
        gemini_api_key="",
        deepseek_api_key="",
    )
    prod_app = create_app(settings_override=prod_settings)
    async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="http://testserver") as client:
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/redoc")).status_code == 404
        assert (await client.get("/openapi.json")).status_code == 404


def test_cloud_postgres_url_normalization_for_vercel() -> None:
    url, args = normalize_async_database_url(
        "postgres://user:pass@ep-cool-pooler.us-east-2.aws.neon.tech/kancingo?sslmode=require&channel_binding=require"
    )
    assert url == "postgresql+asyncpg://user:pass@ep-cool-pooler.us-east-2.aws.neon.tech/kancingo"
    assert args["ssl"] == "require"
    assert args["statement_cache_size"] == 0

    url2, args2 = normalize_async_database_url(
        "postgresql://user:pass@db.supabase.co:6543/postgres?pgbouncer=true&sslmode=require"
    )
    assert url2 == "postgresql+asyncpg://user:pass@db.supabase.co:6543/postgres"
    assert args2["ssl"] == "require"
    assert args2["statement_cache_size"] == 0


def test_json_logger_redacts_secrets_db_urls_and_image_data() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="kancingo.security",
        level=logging.ERROR,
        pathname=__file__,
        lineno=12,
        msg=(
            "Leak test Bearer eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOiIxIn0.sig "
            "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234 "
            "postgres://kancingo:SuperSecretPass@host:5432/db "
            "data:image/jpeg;base64,/9j/4AAQSkZJRg== "
            "-----BEGIN PRIVATE KEY-----\nTOPSECRET\n-----END PRIVATE KEY-----"
        ),
        args=(),
        exc_info=None,
    )
    record.api_key = "sk-secret123456789012345"
    record.image_bytes = b"\xff\xd8\xff\xe0rawdata"
    record.client_email = "sa@kancingo.iam.gserviceaccount.com"

    formatted = formatter.format(record)
    parsed = json.loads(formatted)

    for forbidden in (
        "eyJhbGciOiJIUzI1NiJ9",
        "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234",
        "SuperSecretPass",
        "/9j/4AAQSkZJRg==",
        "TOPSECRET",
        "sk-secret123456789012345",
        "sa@kancingo.iam.gserviceaccount.com",
    ):
        assert forbidden not in formatted

    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["image_bytes"] == "[REDACTED]"
    assert parsed["client_email"] == "[REDACTED]"


def test_alembic_migrations_preserve_existing_data_and_roundtrip_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_refactor_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")

    get_settings.cache_clear()
    try:
        alembic_cfg = Config("alembic.ini")
        # 1. Start at initial schema 20261215_0001 and insert a pre-existing user
        command.upgrade(alembic_cfg, "20261215_0001")
        with sqlite3.connect(db_file) as conn:
            conn.execute(
                "INSERT INTO users (id, firebase_uid) VALUES ('11111111111111111111111111111111', 'existing_uid_001')"
            )
            conn.commit()

        # 2. Upgrade to head (20261227_0002) and confirm existing user is intact
        command.upgrade(alembic_cfg, "head")
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute("SELECT firebase_uid FROM users").fetchall()
            assert rows == [("existing_uid_001",)]
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {
                "users",
                "exception_requests",
                "ai_usage_logs",
                "user_sync_states",
                "controlled_apps",
                "daily_usage_records",
                "behavioral_events",
                "sync_operations",
            } <= tables

        # 3. Clean downgrade to base and re-upgrade to head
        command.downgrade(alembic_cfg, "base")
        command.upgrade(alembic_cfg, "head")
    finally:
        get_settings.cache_clear()


def test_vercel_asgi_entrypoint_exports_fastapi_app() -> None:
    from api.index import app as vercel_app

    assert vercel_app.title == "Kancingo Backend"
