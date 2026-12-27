"""Health check endpoints separating liveness from dependency readiness."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import build_error_payload
from app.db.session import get_db_session
from app.schemas.common import ApiResponse

root_health_router = APIRouter(prefix="/health", tags=["Health"])
v1_health_router = APIRouter(prefix="/health", tags=["Health"])


def _build_liveness_response(settings: Settings) -> ApiResponse[dict]:
    return ApiResponse(
        data={
            "status": "ok",
            "service": settings.app_name,
            "version": settings.app_version,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        message="Layanan berjalan dengan baik.",
    )


async def _build_readiness_response(
    session: AsyncSession,
    settings: Settings,
) -> ApiResponse[dict] | JSONResponse:
    """Verify required database connectivity only.

    Optional AI providers are intentionally NOT required for backend readiness so
    AI outages never block ordinary user authentication or offline-first synchronization.
    """
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=build_error_payload(
                code="DATABASE_UNAVAILABLE",
                message="Koneksi database belum siap.",
            ),
        )

    return ApiResponse(
        data={
            "status": "ready",
            "database": "connected",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        message="Layanan siap menerima permintaan.",
    )


@root_health_router.get("/live", response_model=ApiResponse[dict])
async def liveness_probe(settings: Settings = Depends(get_settings)) -> ApiResponse[dict]:
    """Liveness probe confirming the application process is responding."""
    return _build_liveness_response(settings)


@root_health_router.get("/ready", response_model=ApiResponse[dict])
async def readiness_probe(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[dict] | JSONResponse:
    """Readiness probe verifying PostgreSQL/database connectivity."""
    return await _build_readiness_response(session, settings)


@v1_health_router.get("", response_model=ApiResponse[dict])
async def v1_health_check(settings: Settings = Depends(get_settings)) -> ApiResponse[dict]:
    """Backwards-compatible liveness endpoint at /api/v1/health."""
    return _build_liveness_response(settings)


@v1_health_router.get("/ready", response_model=ApiResponse[dict])
async def v1_readiness_check(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[dict] | JSONResponse:
    """Backwards-compatible readiness endpoint at /api/v1/health/ready."""
    return await _build_readiness_response(session, settings)
