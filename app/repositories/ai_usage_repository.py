"""Repository for AI usage audit logs."""

from __future__ import annotations

import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageLog


class AIUsageRepository:
    """Data access layer for ai_usage_logs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, log: AIUsageLog) -> AIUsageLog:
        self._session.add(log)
        return log

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AIUsageLog], int]:
        count_stmt = select(func.count(AIUsageLog.id)).where(AIUsageLog.user_id == user_id)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(AIUsageLog)
            .where(AIUsageLog.user_id == user_id)
            .order_by(desc(AIUsageLog.created_at))
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(items_stmt)).scalars().all())
        return items, total

