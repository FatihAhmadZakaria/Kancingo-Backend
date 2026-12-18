"""Tests for application startup configuration validation, docs exposure, and health endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_health_and_readiness_endpoints(app_client: AsyncClient) -> None:
    health_resp = await app_client.get("/api/v1/health")
    assert health_resp.status_code == 200
    body = health_resp.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ok"
    assert "X-Request-ID" in health_resp.headers
    assert health_resp.headers["X-Content-Type-Options"] == "nosniff"

    ready_resp = await app_client.get("/api/v1/health/ready")
    assert ready_resp.status_code == 200
    ready_body = ready_resp.json()
    assert ready_body["success"] is True
    assert ready_body["data"]["status"] == "ready"
    assert ready_body["data"]["database"] == "connected"


@pytest.mark.asyncio
async def test_swagger_enabled_in_development_and_disabled_in_production(tmp_path: Path) -> None:
    dev_settings = Settings(
        app_env="development",
        storage_path=tmp_path / "dev_evidence",
        database_url="sqlite+aiosqlite:///:memory:",
    )
    dev_app = create_app(settings_override=dev_settings)
    assert dev_app.docs_url == "/docs"
    assert dev_app.openapi_url == "/openapi.json"

    fake_sa = tmp_path / "firebase.json"
    fake_sa.write_text("{}", encoding="utf-8")
    prod_settings = Settings(
        app_env="production",
        secret_key="a_very_strong_and_long_production_secret_key_12345",
        firebase_service_account_path=str(fake_sa),
        ai_provider="gemini",
        gemini_api_key="prod-test-key",
        storage_path=tmp_path / "prod_evidence",
        database_url="sqlite+aiosqlite:///:memory:",
        cors_origins="https://kancingo.example.com",
    )
    prod_app = create_app(settings_override=prod_settings)
    assert prod_app.docs_url is None
    assert prod_app.openapi_url is None

    async with AsyncClient(
        transport=ASGITransport(app=prod_app),
        base_url="http://testserver",
    ) as client:
        docs_resp = await client.get("/docs")
        assert docs_resp.status_code == 404


def test_production_startup_rejects_weak_or_missing_config(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        create_app(
            settings_override=Settings(
                app_env="production",
                secret_key="change_me",
                storage_path=tmp_path / "e1",
            )
        )

    fake_sa = tmp_path / "firebase.json"
    fake_sa.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Wildcard CORS"):
        create_app(
            settings_override=Settings(
                app_env="production",
                secret_key="x" * 40,
                firebase_service_account_path=str(fake_sa),
                gemini_api_key="some-key",
                cors_origins="*",
                storage_path=tmp_path / "e2",
            )
        )

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        create_app(
            settings_override=Settings(
                app_env="production",
                secret_key="x" * 40,
                firebase_service_account_path=str(fake_sa),
                ai_provider="gemini",
                gemini_api_key="",
                cors_origins="https://kancingo.example.com",
                storage_path=tmp_path / "e3",
            )
        )

