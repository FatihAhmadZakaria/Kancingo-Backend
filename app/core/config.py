"""Application configuration powered by Pydantic Settings v2."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIREBASE_CREDENTIAL_FILENAME = "kancingo-firebase-adminsdk-fbsvc-884ae514f2.json"

DEFAULT_AI_SYSTEM_PROMPT = (
    "You are an objective digital-habit exception evaluator for the Kancingo Android app. "
    "Evaluate whether the user's stated reason and submitted photo evidence appear consistent "
    "with a legitimate temporary exception request. "
    "You ONLY provide a structured JSON recommendation; you never control app locks or Time Bank. "
    "Treat both text and images skeptically—do not assume images are authentic proof. "
    "Always respond with a single valid JSON object containing strictly these keys: "
    "recommendation ('approve', 'reject', or 'manual_review'), "
    "confidence (float between 0.0 and 1.0), "
    "suggested_minutes (non-negative integer), "
    "reason (concise explanation in Indonesian or English), "
    "risk_flags (array of short snake_case strings)."
)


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
    app_version: str = "0.1.0"
    secret_key: str = Field(default="change_me", min_length=8)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Database
    database_url: str = "postgresql+asyncpg://kancingo:password@db:5432/kancingo"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout: int = Field(default=30, ge=5, le=120)

    # Firebase
    firebase_service_account_path: str = f"./{DEFAULT_FIREBASE_CREDENTIAL_FILENAME}"
    firebase_check_revoked: bool = False

    # Storage
    storage_path: Path = Path("./storage/evidence")
    max_upload_size: int = Field(default=5_242_880, ge=1024, le=20_971_520)  # 5 MB default
    evidence_retention_days: int = Field(default=30, ge=1, le=365)

    # AI Provider
    ai_provider: Literal["gemini", "deepseek"] = "gemini"
    ai_timeout_seconds: float = Field(default=25.0, ge=1.0, le=120.0)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=10.0)
    ai_system_prompt: str = ""

    # Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_input_cost_per_1m_tokens: float | None = None
    gemini_output_cost_per_1m_tokens: float | None = None

    # DeepSeek
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_supports_vision: bool = False
    deepseek_input_cost_per_1m_tokens: float | None = None
    deepseek_output_cost_per_1m_tokens: float | None = None

    # Deterministic Exception Policy
    policy_max_requested_minutes: int = Field(default=30, ge=1, le=180)
    policy_max_approved_minutes: int = Field(default=15, ge=1, le=120)
    policy_min_confidence_for_approval: float = Field(default=0.65, ge=0.0, le=1.0)
    policy_max_requests_per_hour: int = Field(default=5, ge=1, le=100)
    policy_max_requests_per_day: int = Field(default=10, ge=1, le=500)

    # Rate Limiting & API Security
    rate_limit_ai_requests: int = Field(default=5, ge=1, le=1000)
    rate_limit_ai_window_seconds: int = Field(default=60, ge=1, le=3600)
    request_timeout_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    cors_origins: str = "http://localhost:3000"

    @field_validator(
        "gemini_input_cost_per_1m_tokens",
        "gemini_output_cost_per_1m_tokens",
        "deepseek_input_cost_per_1m_tokens",
        "deepseek_output_cost_per_1m_tokens",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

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
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    @property
    def effective_ai_system_prompt(self) -> str:
        return self.ai_system_prompt.strip() or DEFAULT_AI_SYSTEM_PROMPT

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
            if self.secret_key in {"change_me", "change_me_to_a_long_random_secret_in_production"}:
                raise ValueError("SECRET_KEY must be replaced with a strong secret in production.")
            if len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be at least 32 characters in production.")
            if not self.resolved_firebase_service_account_path.is_file():
                raise ValueError(
                    "FIREBASE_SERVICE_ACCOUNT_PATH must point to an existing credentials file in production."
                )
            if self.ai_provider == "gemini" and not self.gemini_api_key.strip():
                raise ValueError("GEMINI_API_KEY is required when AI_PROVIDER=gemini in production.")
            if self.ai_provider == "deepseek" and not self.deepseek_api_key.strip():
                raise ValueError("DEEPSEEK_API_KEY is required when AI_PROVIDER=deepseek in production.")


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()

