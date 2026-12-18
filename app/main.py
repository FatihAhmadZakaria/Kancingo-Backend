"""FastAPI application factory and entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.auth.firebase import FirebaseTokenVerifier
from app.core.config import Settings, get_settings
from app.core.exceptions import FirebaseInitializationError, register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import SecurityMiddleware
from app.database.session import dispose_db, init_db
from app.services.storage_service import StorageService

logger = get_logger(__name__)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    settings = settings_override or get_settings()
    settings.validate_startup()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting Kancingo Backend",
            extra={
                "app_env": settings.app_env,
                "app_version": settings.app_version,
                "ai_provider": settings.ai_provider,
            },
        )
        StorageService(settings).ensure_storage_dir()
        if not settings.is_test:
            init_db(settings)
            verifier = FirebaseTokenVerifier(settings)
            application.state.token_verifier = verifier
            try:
                verifier.initialize()
            except FirebaseInitializationError:
                if settings.is_production:
                    raise
                logger.warning(
                    "Firebase Admin SDK was not initialized at startup; "
                    "authenticated endpoints will return 503 until a valid credential file is configured."
                )
        yield
        if not settings.is_test:
            await dispose_db()
        logger.info("Kancingo Backend shutdown complete.")

    # Interactive Swagger/ReDoc docs are enabled in development and disabled in production
    docs_enabled = settings.is_development

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

    app.state.ai_rate_limiter = SlidingWindowRateLimiter(
        max_requests=settings.rate_limit_ai_requests,
        window_seconds=settings.rate_limit_ai_window_seconds,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.parsed_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )
    app.add_middleware(
        SecurityMiddleware,
        request_timeout_seconds=settings.request_timeout_seconds,
    )

    register_exception_handlers(app)
    app.include_router(api_v1_router)

    return app


app = create_app()

