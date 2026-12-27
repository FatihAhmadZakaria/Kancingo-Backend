"""Application configuration powered by Pydantic Settings v2.

Supports local Windows development, automated testing, and Vercel serverless deployments.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIREBASE_CREDENTIAL_FILENAME = "kancingo-firebase-adminsdk-fbsvc-884ae514f2.json"


class Settings(BaseSettings):
    """Typed, validated runtime configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_name: str = "Kancingo Backend"
    app_version: str = "2.0.0"
    debug: bool = False
    secret_key: str = Field(default="dev_secret_key_change_me", min_length=8)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Database (PostgreSQL Async for production; SQLite async for local fallback/tests)
    database_url: str = "postgresql+asyncpg://kancingo:password@localhost:5432/kancingo"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout: int = Field(default=30, ge=5, le=120)
    db_use_null_pool: bool | None = None
    db_disable_prepared_statements: bool = False

    # Firebase Authentication (Env vars preferred for Vercel; JSON file fallback for local dev)
    firebase_project_id: str = ""
    firebase_client_email: str = ""
    firebase_private_key: str = ""
    firebase_service_account_json: str = ""
    firebase_service_account_path: str = f"./{DEFAULT_FIREBASE_CREDENTIAL_FILENAME}"
    firebase_check_revoked: bool = False

    # Temporary Image Validation (strictly in-memory; never stored persistently)
    max_image_upload_mb: float = Field(default=4.0, gt=0.1, le=10.0)
    max_upload_size: int | None = None  # Optional legacy byte override
    max_image_width: int = Field(default=4096, ge=128, le=12000)
    max_image_height: int = Field(default=4096, ge=128, le=12000)
    max_image_pixels: int = Field(default=16_000_000, ge=100_000, le=50_000_000)

    # AI Provider Configuration (gemini | deepseek)
    ai_provider: Literal["gemini", "deepseek"] = "gemini"
    ai_insight_provider: Literal["gemini", "deepseek"] | None = None
    ai_request_timeout_seconds: float = Field(default=25.0, ge=1.0, le=55.0)
    ai_timeout_seconds: float | None = None  # Legacy env var alias
    ai_max_retries: int = Field(default=1, ge=0, le=3)
    ai_retry_backoff_seconds: float = Field(default=0.75, ge=0.0, le=5.0)
    ai_system_prompt: str = ""

    # Google Gemini (multimodal vision + text)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_supports_vision: bool = True
    gemini_input_cost_per_1m_tokens: float | None = None
    gemini_output_cost_per_1m_tokens: float | None = None

    # DeepSeek (text-first; vision disabled by default unless explicitly supported by configured model)
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_supports_vision: bool = False
    deepseek_input_cost_per_1m_tokens: float | None = None
    deepseek_output_cost_per_1m_tokens: float | None = None

    # Deterministic Backend Permission Policy
    policy_max_requested_minutes: int = Field(default=30, ge=1, le=180)
    policy_max_approved_minutes: int = Field(default=15, ge=1, le=120)
    policy_min_confidence_for_approval: float = Field(default=0.65, ge=0.0, le=1.0)
    policy_max_requests_per_hour: int = Field(default=5, ge=1, le=100)
    policy_max_requests_per_day: int = Field(default=10, ge=1, le=500)

    # API Security & Request Guard
    request_timeout_seconds: float = Field(default=45.0, ge=5.0, le=60.0)
    cors_origins: str = "http://localhost:3000"

    @field_validator(
        "gemini_input_cost_per_1m_tokens",
        "gemini_output_cost_per_1m_tokens",
        "deepseek_input_cost_per_1m_tokens",
        "deepseek_output_cost_per_1m_tokens",
        "ai_insight_provider",
        "ai_timeout_seconds",
        "max_upload_size",
        "db_use_null_pool",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    @property
    def is_serverless(self) -> bool:
        return bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))

    @property
    def effective_use_null_pool(self) -> bool:
        if self.db_use_null_pool is not None:
            return self.db_use_null_pool
        return self.is_serverless

    @property
    def effective_max_upload_bytes(self) -> int:
        if self.max_upload_size is not None and self.max_upload_size > 0:
            return self.max_upload_size
        return int(self.max_image_upload_mb * 1024 * 1024)

    @property
    def effective_ai_timeout_seconds(self) -> float:
        if self.ai_timeout_seconds is not None and self.ai_timeout_seconds > 0:
            return self.ai_timeout_seconds
        return self.ai_request_timeout_seconds

    @property
    def effective_insight_provider(self) -> Literal["gemini", "deepseek"]:
        return self.ai_insight_provider or self.ai_provider

    @property
    def has_firebase_env_credentials(self) -> bool:
        if self.firebase_service_account_json.strip():
            return True
        return bool(
            self.firebase_project_id.strip()
            and self.firebase_client_email.strip()
            and self.firebase_private_key.strip()
        )

    @property
    def resolved_firebase_service_account_path(self) -> Path:
        """Resolve Firebase credential path relative to PROJECT_ROOT, never terminal CWD."""
        raw = self.firebase_service_account_path.strip()
        if not raw:
            return (PROJECT_ROOT / DEFAULT_FIREBASE_CREDENTIAL_FILENAME).resolve()
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
        return (PROJECT_ROOT / candidate).resolve()

    @property
    def parsed_cors_origins(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        if self.is_production and "*" in origins:
            raise ValueError("Wildcard CORS origin '*' is forbidden in production.")
        return origins

    def validate_startup(self) -> None:
        """Enforce mandatory startup configuration invariants."""
        if not self.database_url.strip():
            raise ValueError("DATABASE_URL must be configured.")

        if self.policy_max_approved_minutes > self.policy_max_requested_minutes:
            raise ValueError(
                "POLICY_MAX_APPROVED_MINUTES cannot exceed POLICY_MAX_REQUESTED_MINUTES."
            )

        # Trigger CORS production guard
        _ = self.parsed_cors_origins

        if self.is_production:
            if self.debug:
                raise ValueError("DEBUG must be false in production.")
            if self.secret_key in {
                "change_me",
                "dev_secret_key_change_me",
                "change_me_to_a_long_random_secret_in_production",
            }:
                raise ValueError("SECRET_KEY must be replaced with a strong secret in production.")
            if len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be at least 32 characters in production.")
            if not (self.has_firebase_env_credentials or self.resolved_firebase_service_account_path.is_file()):
                raise ValueError(
                    "Firebase credentials must be configured via environment variables "
                    "(FIREBASE_PROJECT_ID, FIREBASE_CLIENT_EMAIL, FIREBASE_PRIVATE_KEY or "
                    "FIREBASE_SERVICE_ACCOUNT_JSON) or FIREBASE_SERVICE_ACCOUNT_PATH in production."
                )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
