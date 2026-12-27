"""Shared Pytest fixtures with mocked Firebase Auth, mocked AI providers, and isolated async DB."""

from __future__ import annotations

import io
from collections.abc import AsyncGenerator
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.ai.providers.base import (
    AIPermissionEvaluation,
    AIPermissionInput,
    AIPermissionProviderResult,
    BaseAIProvider,
    BehavioralInsightInput,
    BehavioralInsightOutput,
    BehavioralInsightProviderResult,
)
from app.api.dependencies import (
    get_ai_provider,
    get_insight_ai_provider,
    get_token_verifier,
)
from app.auth.firebase import VerifiedFirebaseUser
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.db.base import Base
from app.db.session import get_db_session
from app.main import create_app
import app.models  # noqa: F401


class FakeFirebaseVerifier:
    """In-memory mock Firebase verifier supporting valid, expired, revoked, and invalid tokens."""

    def __init__(self) -> None:
        self.tokens: dict[str, VerifiedFirebaseUser] = {
            "valid-token-user-a": VerifiedFirebaseUser(
                uid="firebase_uid_user_a",
                email="usera@example.com",
                email_verified=True,
            ),
            "valid-token-user-b": VerifiedFirebaseUser(
                uid="firebase_uid_user_b",
                email="userb@example.com",
                email_verified=True,
            ),
        }

    async def verify_id_token(self, id_token: str) -> VerifiedFirebaseUser:
        if id_token == "expired-token":
            raise AuthenticationError(
                code="TOKEN_EXPIRED",
                message="Token autentikasi telah kedaluwarsa.",
            )
        if id_token == "revoked-token":
            raise AuthenticationError(
                code="TOKEN_REVOKED",
                message="Token autentikasi telah dicabut.",
            )
        user = self.tokens.get(id_token)
        if user is None:
            raise AuthenticationError(
                code="INVALID_TOKEN",
                message="Token autentikasi tidak valid.",
            )
        return user


class MockAIProvider(BaseAIProvider):
    """Configurable mock AI provider for permission verification and behavioral insights."""

    def __init__(
        self,
        *,
        provider: str = "gemini",
        model: str = "gemini-2.5-flash",
        supports_vision: bool = True,
        permission_result: AIPermissionProviderResult | None = None,
        insight_result: BehavioralInsightProviderResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self._provider = provider
        self._model = model
        self._supports_vision = supports_vision
        self.permission_calls: list[AIPermissionInput] = []
        self.insight_calls: list[BehavioralInsightInput] = []
        self._error = error
        self._permission_result = permission_result or AIPermissionProviderResult(
            evaluation=AIPermissionEvaluation(
                recommendation="approve",
                confidence=0.88,
                suggested_minutes=5,
                reason="Alasan dan foto bukti terlihat konsisten dengan kebutuhan mendesak.",
                risk_flags=[],
            ),
            provider=provider,
            model=model,
            input_tokens=210,
            output_tokens=45,
        )
        self._insight_result = insight_result or BehavioralInsightProviderResult(
            insight=BehavioralInsightOutput(
                summary="Kepatuhan harianmu stabil sepanjang minggu ini.",
                observed_patterns=["Penggunaan aplikasi terkontrol menurun di hari kerja."],
                practical_recommendations=["Pertahankan jeda 15 menit sebelum membuka media sosial."],
                encouragement="Capy bangga dengan progres fokusmu!",
            ),
            provider=provider,
            model=model,
            input_tokens=140,
            output_tokens=60,
        )

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    def set_supports_vision(self, supported: bool) -> None:
        self._supports_vision = supported

    def set_permission_result(self, result: AIPermissionProviderResult) -> None:
        self._error = None
        self._permission_result = result

    def set_insight_result(self, result: BehavioralInsightProviderResult) -> None:
        self._error = None
        self._insight_result = result

    def set_error(self, error: Exception) -> None:
        self._error = error

    async def evaluate_permission(self, payload: AIPermissionInput) -> AIPermissionProviderResult:
        self.permission_calls.append(payload)
        if self._error is not None:
            raise self._error
        return self._permission_result

    async def generate_behavioral_insight(
        self,
        payload: BehavioralInsightInput,
    ) -> BehavioralInsightProviderResult:
        self.insight_calls.append(payload)
        if self._error is not None:
            raise self._error
        return self._insight_result


def make_test_image_bytes(
    *,
    fmt: str = "JPEG",
    size: tuple[int, int] = (64, 64),
    color: tuple[int, int, int] = (40, 120, 200),
    include_exif: bool = False,
) -> bytes:
    """Create a valid in-memory image (JPEG, PNG, or WEBP), optionally with EXIF metadata."""
    mode = "RGB" if fmt == "JPEG" else "RGBA"
    fill: Any = color if mode == "RGB" else (*color, 255)
    img = Image.new(mode, size, fill)
    buf = io.BytesIO()
    save_kwargs: dict[str, Any] = {}
    if fmt == "JPEG" and include_exif:
        exif = img.getexif()
        exif[271] = "TestPhoneMaker"
        exif[272] = "SensitiveGPSCameraModel"
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        secret_key="test_secret_key_for_unit_tests_only_32chars",
        database_url="sqlite+aiosqlite:///:memory:",
        max_image_upload_mb=4.0,
        max_image_width=2048,
        max_image_height=2048,
        max_image_pixels=4_194_304,
        ai_provider="gemini",
        ai_insight_provider="deepseek",
        gemini_api_key="dummy-test-key",
        gemini_model="gemini-2.5-flash",
        gemini_supports_vision=True,
        gemini_input_cost_per_1m_tokens=0.10,
        gemini_output_cost_per_1m_tokens=0.40,
        deepseek_api_key="dummy-deepseek-key",
        deepseek_model="deepseek-chat",
        deepseek_supports_vision=False,
        ai_request_timeout_seconds=5.0,
        ai_max_retries=1,
        ai_retry_backoff_seconds=0.0,
        policy_max_requested_minutes=30,
        policy_max_approved_minutes=15,
        policy_min_confidence_for_approval=0.65,
        policy_max_requests_per_hour=10,
        policy_max_requests_per_day=20,
        cors_origins="http://localhost:3000",
    )


@pytest_asyncio.fixture
async def db_session_factory(
    test_settings: Settings,
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    engine = create_async_engine(test_settings.database_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def fake_verifier() -> FakeFirebaseVerifier:
    return FakeFirebaseVerifier()


@pytest.fixture
def mock_ai_provider() -> MockAIProvider:
    return MockAIProvider(provider="gemini", model="gemini-2.5-flash", supports_vision=True)


@pytest.fixture
def mock_insight_provider() -> MockAIProvider:
    return MockAIProvider(provider="deepseek", model="deepseek-chat", supports_vision=False)


@pytest_asyncio.fixture
async def app_client(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
    fake_verifier: FakeFirebaseVerifier,
    mock_ai_provider: MockAIProvider,
    mock_insight_provider: MockAIProvider,
) -> AsyncGenerator[AsyncClient, None]:
    app = create_app(settings_override=test_settings)

    async def override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_token_verifier] = lambda: fake_verifier
    app.dependency_overrides[get_ai_provider] = lambda: mock_ai_provider
    app.dependency_overrides[get_insight_ai_provider] = lambda: mock_insight_provider

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
