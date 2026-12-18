"""Tests for structured log redaction, rate limiter enforcement, and Alembic migration execution."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import AsyncClient

from app.core.logging import JsonFormatter
from app.core.rate_limit import SlidingWindowRateLimiter
from tests.conftest import make_test_image_bytes


def test_json_logger_redacts_tokens_and_api_keys() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="kancingo.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Failed auth for Bearer eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOiIxMjMifQ.sigvalue with AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234",
        args=(),
        exc_info=None,
    )
    record.api_key = "sk-supersecretkey1234567890"
    record.evidence_bytes = b"\xff\xd8\xff\xe0rawimage"

    formatted = formatter.format(record)
    parsed = json.loads(formatted)

    assert "eyJhbGciOiJIUzI1NiJ9" not in formatted
    assert "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234" not in formatted
    assert "sk-supersecretkey1234567890" not in formatted
    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["evidence_bytes"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_ai_endpoint_rate_limiter_enforces_429(
    app_client: AsyncClient,
    test_rate_limiter: SlidingWindowRateLimiter,
) -> None:
    # Tighten limiter to 1 request per window for this test
    test_rate_limiter._max_requests = 1
    img_bytes = make_test_image_bytes(fmt="PNG")

    first = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Permintaan pertama untuk cek rate limit.", "requested_minutes": "5"},
        files={"evidence": ("r1.png", img_bytes, "image/png")},
    )
    assert first.status_code == 201

    second = await app_client.post(
        "/api/v1/exceptions",
        headers={"Authorization": "Bearer valid-token-user-a"},
        data={"reason": "Permintaan kedua melebihi rate limit.", "requested_minutes": "5"},
        files={"evidence": ("r2.png", img_bytes, "image/png")},
    )
    assert second.status_code == 429
    assert second.json()["success"] is False
    assert second.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert "Retry-After" in second.headers


def test_alembic_upgrade_and_downgrade_migration_integrity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")

    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")
        command.downgrade(alembic_cfg, "base")
        command.upgrade(alembic_cfg, "head")
    finally:
        get_settings.cache_clear()

