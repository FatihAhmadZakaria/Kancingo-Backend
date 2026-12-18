"""API v1 router aggregating all versioned endpoints."""

from fastapi import APIRouter

from app.api.v1.endpoints import ai, exceptions, health, users

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(exceptions.router)
api_v1_router.include_router(ai.router)

