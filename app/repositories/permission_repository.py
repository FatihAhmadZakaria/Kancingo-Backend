"""Repository for AI permission request metadata."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.permission_request import PermissionRequest, PermissionStatus


class PermissionRepository:
    """Data access layer for exception_requests (AI permission metadata)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, request_obj: PermissionRequest) -> PermissionRequest:
        self._session.add(request_obj)
        return request_obj

    async def get_by_id(self, request_id: uuid.UUID) -> PermissionRequest | None:
        stmt = select(PermissionRequest).where(PermissionRequest.id == request_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_client_request_id(
        self,
        *,
        user_id: uuid.UUID,
        client_request_id: str,
    ) -> PermissionRequest | None:
        stmt = select(PermissionRequest).where(
            PermissionRequest.user_id == user_id,
            PermissionRequest.client_request_id == client_request_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        status: PermissionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> tuple[list[PermissionRequest], int]:
        base_filter = [PermissionRequest.user_id == user_id]
        if status is not None:
            base_filter.append(PermissionRequest.status == status)

        count_stmt = select(func.count(PermissionRequest.id)).where(*base_filter)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        order_expr = (
            asc(PermissionRequest.created_at)
            if sort_order == "asc"
            else desc(PermissionRequest.created_at)
        )
        items_stmt = (
            select(PermissionRequest)
            .where(*base_filter)
            .order_by(order_expr)
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(items_stmt)).scalars().all())
        return items, total

    async def list_since_revision(
        self,
        *,
        user_id: uuid.UUID,
        since_revision: int,
        limit: int = 200,
    ) -> list[PermissionRequest]:
        stmt = (
            select(PermissionRequest)
            .where(PermissionRequest.user_id == user_id)
            .order_by(asc(PermissionRequest.created_at))
            .limit(limit)
        )
        if since_revision > 0:
            stmt = stmt.where(
                PermissionRequest.sync_revision.is_not(None),
                PermissionRequest.sync_revision > since_revision,
            )
        return list((await self._session.execute(stmt)).scalars().all())

    async def count_for_user_since(self, *, user_id: uuid.UUID, since: datetime) -> int:
        stmt = select(func.count(PermissionRequest.id)).where(
            PermissionRequest.user_id == user_id,
            PermissionRequest.created_at >= since,
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def delete(self, request_obj: PermissionRequest) -> None:
        await self._session.delete(request_obj)
