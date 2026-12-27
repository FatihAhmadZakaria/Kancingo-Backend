"""Repository for offline-first synchronization state, controlled apps, usage, and events."""

from __future__ import annotations

import uuid

from sqlalchemy import asc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sync import (
    BehavioralEvent,
    ControlledApp,
    DailyUsageRecord,
    SyncOperation,
    UserSyncState,
)


class SyncRepository:
    """User-scoped data access layer for cloud synchronization records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_sync_state(self, user_id: uuid.UUID) -> UserSyncState | None:
        stmt = select(UserSyncState).where(UserSyncState.user_id == user_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_or_create_sync_state(self, user_id: uuid.UUID) -> UserSyncState:
        existing = await self.get_sync_state(user_id)
        if existing is not None:
            return existing

        state = UserSyncState(user_id=user_id)
        try:
            async with self._session.begin_nested():
                self._session.add(state)
                await self._session.flush()
            return state
        except IntegrityError:
            existing = await self.get_sync_state(user_id)
            if existing is not None:
                return existing
            raise

    async def get_sync_operation(
        self,
        *,
        user_id: uuid.UUID,
        operation_id: str,
    ) -> SyncOperation | None:
        stmt = select(SyncOperation).where(
            SyncOperation.user_id == user_id,
            SyncOperation.operation_id == operation_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    def add_sync_operation(self, operation: SyncOperation) -> SyncOperation:
        self._session.add(operation)
        return operation

    async def get_controlled_app(
        self,
        *,
        user_id: uuid.UUID,
        package_name: str,
    ) -> ControlledApp | None:
        stmt = select(ControlledApp).where(
            ControlledApp.user_id == user_id,
            ControlledApp.package_name == package_name,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_controlled_apps(
        self,
        *,
        user_id: uuid.UUID,
        since_revision: int = 0,
        include_deleted: bool = True,
    ) -> list[ControlledApp]:
        stmt = (
            select(ControlledApp)
            .where(ControlledApp.user_id == user_id)
            .order_by(asc(ControlledApp.sync_revision), asc(ControlledApp.package_name))
        )
        if since_revision > 0:
            stmt = stmt.where(ControlledApp.sync_revision > since_revision)
        if not include_deleted:
            stmt = stmt.where(ControlledApp.is_deleted.is_(False))
        return list((await self._session.execute(stmt)).scalars().all())

    def add_controlled_app(self, app_row: ControlledApp) -> ControlledApp:
        self._session.add(app_row)
        return app_row

    async def get_daily_usage(
        self,
        *,
        user_id: uuid.UUID,
        date_key: str,
    ) -> DailyUsageRecord | None:
        stmt = select(DailyUsageRecord).where(
            DailyUsageRecord.user_id == user_id,
            DailyUsageRecord.date_key == date_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_daily_usage(
        self,
        *,
        user_id: uuid.UUID,
        since_revision: int = 0,
        limit: int = 365,
    ) -> list[DailyUsageRecord]:
        stmt = (
            select(DailyUsageRecord)
            .where(DailyUsageRecord.user_id == user_id)
            .order_by(asc(DailyUsageRecord.date_key))
            .limit(limit)
        )
        if since_revision > 0:
            stmt = stmt.where(DailyUsageRecord.sync_revision > since_revision)
        return list((await self._session.execute(stmt)).scalars().all())

    def add_daily_usage(self, row: DailyUsageRecord) -> DailyUsageRecord:
        self._session.add(row)
        return row

    async def get_behavioral_event(
        self,
        *,
        user_id: uuid.UUID,
        client_event_id: str,
    ) -> BehavioralEvent | None:
        stmt = select(BehavioralEvent).where(
            BehavioralEvent.user_id == user_id,
            BehavioralEvent.client_event_id == client_event_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_behavioral_events(
        self,
        *,
        user_id: uuid.UUID,
        since_revision: int = 0,
        limit: int = 500,
    ) -> list[BehavioralEvent]:
        stmt = (
            select(BehavioralEvent)
            .where(BehavioralEvent.user_id == user_id)
            .order_by(asc(BehavioralEvent.sync_revision), asc(BehavioralEvent.occurred_at))
            .limit(limit)
        )
        if since_revision > 0:
            stmt = stmt.where(BehavioralEvent.sync_revision > since_revision)
        return list((await self._session.execute(stmt)).scalars().all())

    def add_behavioral_event(self, event: BehavioralEvent) -> BehavioralEvent:
        self._session.add(event)
        return event
