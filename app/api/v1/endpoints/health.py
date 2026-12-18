"""Health check and readiness endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import build_error_payload
from app.database.session import get_db_session
from app.schemas.common import ApiResponse

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", response_model=ApiResponse[dict])
async def health_check(settings: Settings = Depends(get_settings)) -> ApiResponse[dict]:
    """Lightweight liveness probe."""
    return ApiResponse(
        data={
            "status": "ok",
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.app_env,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        message="Layanan berjalan dengan baik.",
    )


@router.get("/ready", response_model=ApiResponse[dict])
async def readiness_check(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[dict] | JSONResponse:
    """Readiness probe verifying PostgreSQL connectivity."""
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
            "ai_provider": settings.ai_provider,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        message="Layanan siap menerima permintaan.",
    )

