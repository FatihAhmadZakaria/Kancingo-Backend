"""Offline-first cloud synchronization and guest migration endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_current_user, get_sync_service
from app.models.user import User
from app.schemas.common import ApiResponse
from app.schemas.sync import (
    GuestMigrationRequest,
    GuestMigrationResponse,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)
from app.services.sync_service import SyncService

router = APIRouter(prefix="/sync", tags=["Offline Synchronization"])


@router.post("/push", response_model=ApiResponse[SyncPushResponse])
async def push_offline_changes(
    payload: SyncPushRequest,
    current_user: User = Depends(get_current_user),
    sync_service: SyncService = Depends(get_sync_service),
) -> ApiResponse[SyncPushResponse]:
    """Upload locally created/modified Android Room records idempotently."""
    result = await sync_service.push_changes(user=current_user, payload=payload)
    return ApiResponse(
        data=result,
        message="Sinkronisasi perubahan lokal berhasil diproses.",
    )


@router.get("/pull", response_model=ApiResponse[SyncPullResponse])
async def pull_cloud_changes(
    since_revision: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    sync_service: SyncService = Depends(get_sync_service),
) -> ApiResponse[SyncPullResponse]:
    """Download initial cloud backup (since_revision=0) or incremental delta changes."""
    result = await sync_service.pull_changes(
        user=current_user,
        since_revision=since_revision,
    )
    return ApiResponse(
        data=result,
        message="Data sinkronisasi cloud berhasil diambil.",
    )


@router.post("/guest-migration", response_model=ApiResponse[GuestMigrationResponse])
async def migrate_guest_progress(
    payload: GuestMigrationRequest,
    current_user: User = Depends(get_current_user),
    sync_service: SyncService = Depends(get_sync_service),
) -> ApiResponse[GuestMigrationResponse]:
    """Migrate offline Guest Mode progress into an authenticated account safely."""
    result = await sync_service.migrate_guest_data(user=current_user, payload=payload)
    return ApiResponse(
        data=result,
        message="Proses migrasi data tamu selesai diproses.",
    )
