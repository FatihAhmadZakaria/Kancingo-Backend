"""API v1 router aggregating all versioned endpoints."""

from fastapi import APIRouter

from app.api.v1.endpoints import ai, health, permissions, sync, users

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.v1_health_router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(sync.router)
api_v1_router.include_router(permissions.router)
api_v1_router.include_router(permissions.legacy_exceptions_router)
api_v1_router.include_router(ai.router)
