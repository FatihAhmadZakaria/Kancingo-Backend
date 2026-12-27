"""AI permission verification endpoints (ephemeral image processing, metadata-only history)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.api.dependencies import get_current_user, get_permission_service
from app.models.permission_request import PermissionStatus
from app.models.user import User
from app.schemas.common import ApiResponse, PaginationMeta
from app.schemas.permission import PermissionRequestListResponse, PermissionRequestResponse
from app.services.permission_service import PermissionService

router = APIRouter(prefix="/permissions", tags=["AI Permission Verification"])
legacy_exceptions_router = APIRouter(
    prefix="/exceptions",
    tags=["AI Permission Verification (Legacy Alias)"],
    include_in_schema=False,
)


async def _handle_verify(
    *,
    reason: str,
    requested_minutes: int,
    evidence: UploadFile,
    client_request_id: str | None,
    package_name: str | None,
    app_name: str | None,
    current_user: User,
    service: PermissionService,
) -> ApiResponse[PermissionRequestResponse]:
    created = await service.verify_and_record(
        user=current_user,
        reason=reason,
        requested_minutes=requested_minutes,
        evidence_upload=evidence,
        client_request_id=client_request_id,
        package_name=package_name,
        app_name=app_name,
    )
    return ApiResponse(
        data=PermissionRequestResponse.model_validate(created),
        message="Permintaan izin berhasil diverifikasi.",
    )


async def _handle_list(
    *,
    status_filter: PermissionStatus | None,
    limit: int,
    offset: int,
    sort_order: Literal["asc", "desc"],
    current_user: User,
    service: PermissionService,
) -> ApiResponse[PermissionRequestListResponse]:
    items, total = await service.list_requests(
        user=current_user,
        status=status_filter,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
    )
    payload = PermissionRequestListResponse(
        items=[PermissionRequestResponse.model_validate(item) for item in items],
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        ),
    )
    return ApiResponse(
        data=payload,
        message="Riwayat permintaan izin berhasil diambil.",
    )


@router.post(
    "/verify",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResponse[PermissionRequestResponse],
)
async def verify_permission_request(
    reason: str = Form(..., min_length=1, max_length=1000),
    requested_minutes: int = Form(..., ge=1, le=180),
    evidence: UploadFile = File(...),
    client_request_id: str | None = Form(default=None, max_length=128),
    package_name: str | None = Form(default=None, max_length=255),
    app_name: str | None = Form(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestResponse]:
    """Verify a temporary unlock request with an ephemeral photo copy (never stored permanently)."""
    return await _handle_verify(
        reason=reason,
        requested_minutes=requested_minutes,
        evidence=evidence,
        client_request_id=client_request_id,
        package_name=package_name,
        app_name=app_name,
        current_user=current_user,
        service=service,
    )


@router.get("", response_model=ApiResponse[PermissionRequestListResponse])
async def list_permission_requests(
    status_filter: PermissionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestListResponse]:
    """List paginated AI permission decision metadata belonging strictly to the authenticated user."""
    return await _handle_list(
        status_filter=status_filter,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
        current_user=current_user,
        service=service,
    )


@router.get("/{request_id}", response_model=ApiResponse[PermissionRequestResponse])
async def get_permission_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestResponse]:
    """Retrieve a single permission decision metadata record after verifying ownership."""
    request_obj = await service.get_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data=PermissionRequestResponse.model_validate(request_obj),
        message="Detail permintaan izin berhasil diambil.",
    )


@router.delete("/{request_id}", response_model=ApiResponse[dict])
async def delete_permission_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[dict]:
    """Delete a user-owned permission decision metadata record if not actively processing."""
    await service.delete_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data={"deleted_id": str(request_id)},
        message="Permintaan izin berhasil dihapus.",
    )


# Backwards-compatible aliases for previous /api/v1/exceptions endpoints (excluding removed /evidence)
@legacy_exceptions_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResponse[PermissionRequestResponse],
)
async def legacy_create_exception_request(
    reason: str = Form(..., min_length=1, max_length=1000),
    requested_minutes: int = Form(..., ge=1, le=180),
    evidence: UploadFile = File(...),
    client_request_id: str | None = Form(default=None, max_length=128),
    package_name: str | None = Form(default=None, max_length=255),
    app_name: str | None = Form(default=None, max_length=255),
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestResponse]:
    return await _handle_verify(
        reason=reason,
        requested_minutes=requested_minutes,
        evidence=evidence,
        client_request_id=client_request_id,
        package_name=package_name,
        app_name=app_name,
        current_user=current_user,
        service=service,
    )


@legacy_exceptions_router.get("", response_model=ApiResponse[PermissionRequestListResponse])
async def legacy_list_exception_requests(
    status_filter: PermissionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestListResponse]:
    return await _handle_list(
        status_filter=status_filter,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
        current_user=current_user,
        service=service,
    )


@legacy_exceptions_router.get("/{request_id}", response_model=ApiResponse[PermissionRequestResponse])
async def legacy_get_exception_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[PermissionRequestResponse]:
    request_obj = await service.get_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data=PermissionRequestResponse.model_validate(request_obj),
        message="Detail permintaan izin berhasil diambil.",
    )


@legacy_exceptions_router.delete("/{request_id}", response_model=ApiResponse[dict])
async def legacy_delete_exception_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: PermissionService = Depends(get_permission_service),
) -> ApiResponse[dict]:
    await service.delete_request_for_user(user=current_user, request_id=request_id)
    return ApiResponse(
        data={"deleted_id": str(request_id)},
        message="Permintaan izin berhasil dihapus.",
    )
