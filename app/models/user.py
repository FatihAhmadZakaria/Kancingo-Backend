"""User backend reference model (identity remains authoritative in Firebase Auth)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.ai_usage import AIUsageLog
    from app.models.permission_request import PermissionRequest
    from app.models.sync import (
        BehavioralEvent,
        ControlledApp,
        DailyUsageRecord,
        SyncOperation,
        UserSyncState,
    )


class User(TimestampMixin, Base):
    """Backend user reference keyed strictly by verified Firebase UID.

    Never stores Firebase passwords; guest users operate entirely offline on Android
    without creating a backend row until they sign in / migrate.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    firebase_uid: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        index=True,
        nullable=False,
    )

    permission_requests: Mapped[list[PermissionRequest]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    ai_usage_logs: Mapped[list[AIUsageLog]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    sync_state: Mapped[UserSyncState | None] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    controlled_apps: Mapped[list[ControlledApp]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    daily_usage_records: Mapped[list[DailyUsageRecord]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    behavioral_events: Mapped[list[BehavioralEvent]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    sync_operations: Mapped[list[SyncOperation]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
