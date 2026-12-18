"""Repository for exception requests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.exception_request import ExceptionRequest, ExceptionStatus


class ExceptionRepository:
    """Data access layer for exception_requests."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, request_obj: ExceptionRequest) -> ExceptionRequest:
        self._session.add(request_obj)
        return request_obj

    async def get_by_id(self, request_id: uuid.UUID) -> ExceptionRequest | None:
        stmt = (
            select(ExceptionRequest)
            .options(selectinload(ExceptionRequest.evidence))
            .where(ExceptionRequest.id == request_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        status: ExceptionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> tuple[list[ExceptionRequest], int]:
        base_filter = [ExceptionRequest.user_id == user_id]
        if status is not None:
            base_filter.append(ExceptionRequest.status == status)

        count_stmt = select(func.count(ExceptionRequest.id)).where(*base_filter)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        order_expr = (
            asc(ExceptionRequest.created_at)
            if sort_order == "asc"
            else desc(ExceptionRequest.created_at)
        )
        items_stmt = (
            select(ExceptionRequest)
            .options(selectinload(ExceptionRequest.evidence))
            .where(*base_filter)
            .order_by(order_expr)
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(items_stmt)).scalars().all())
        return items, total

    async def count_for_user_since(self, *, user_id: uuid.UUID, since: datetime) -> int:
        stmt = select(func.count(ExceptionRequest.id)).where(
            ExceptionRequest.user_id == user_id,
            ExceptionRequest.created_at >= since,
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def delete(self, request_obj: ExceptionRequest) -> None:
        await self._session.delete(request_obj)

