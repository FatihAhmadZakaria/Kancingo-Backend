"""Offline-first cloud synchronization and backup ORM models.

Designed to complement Android's Room database as the cloud sync, backup, and
cross-device restoration layer with server-authoritative monotonic revisions,
idempotent event deduplication, and deletion tombstones.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utc_now

if TYPE_CHECKING:
    from app.models.user import User


class UserSyncState(TimestampMixin, Base):
    """Per-user authoritative cloud state for preferences, Time Bank, Locker mode, and Global Level.

    Uses a monotonic server `sync_revision` cursor for incremental synchronization and explicit
    entity versions (`preferences_version`, `locker_version`) for conflict resolution.
    """

    __tablename__ = "user_sync_states"
    __table_args__ = (
        CheckConstraint("current_level >= 1 AND current_level <= 10", name="current_level_range"),
        CheckConstraint("time_bank_used_minutes_today >= 0", name="time_bank_used_non_negative"),
        CheckConstraint("focus_streak_days >= 0", name="focus_streak_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    sync_revision: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    # User preferences (version-based LWW)
    preferences: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
    )
    preferences_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # App Locker & Global Time Bank snapshot
    locker_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    protection_mode: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    starting_daily_limit_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_time_bank_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_bank_used_minutes_today: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    time_bank_date_key: Mapped[str | None] = mapped_column(String(10), nullable=True)

    # Global behavioral progression (Levels 1-10, Bronze..Diamond, independent of protection_mode)
    current_level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    highest_rank_achieved: Mapped[str] = mapped_column(String(16), default="BRONZE", nullable=False)
    unlocked_ranks: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=lambda: ["BRONZE"],
        nullable=False,
    )
    next_evaluation_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    processed_evaluation_ids: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        nullable=False,
    )
    weekly_compliant_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    weekly_evaluated_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    focus_streak_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    emergency_unlock_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    blocked_attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    guest_migrated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="sync_state")


class ControlledApp(TimestampMixin, Base):
    """Synchronized App Locker controlled application entry with deletion tombstone support."""

    __tablename__ = "controlled_apps"
    __table_args__ = (
        UniqueConstraint("user_id", "package_name", name="user_package_name"),
        Index("ix_controlled_apps_user_revision", "user_id", "sync_revision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    cooldown_ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    sync_revision: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    user: Mapped[User] = relationship(back_populates="controlled_apps")


class DailyUsageRecord(TimestampMixin, Base):
    """Deduplicated daily screen time and compliance snapshot keyed by (user_id, date_key)."""

    __tablename__ = "daily_usage_records"
    __table_args__ = (
        UniqueConstraint("user_id", "date_key", name="user_date_key"),
        CheckConstraint("total_minutes >= 0", name="total_minutes_non_negative"),
        CheckConstraint("controlled_apps_minutes >= 0", name="controlled_apps_minutes_non_negative"),
        Index("ix_daily_usage_records_user_revision", "user_id", "sync_revision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    date_key: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    total_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    controlled_apps_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    daily_limit_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_compliant: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sync_revision: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    user: Mapped[User] = relationship(back_populates="daily_usage_records")


class BehavioralEvent(Base):
    """Immutable, idempotent behavioral event log keyed by stable client_event_id.

    Prevents duplicate punishments, duplicate weekly level progressions, and duplicate
    Emergency Unlock records across offline retries or cross-device syncs.
    """

    __tablename__ = "behavioral_events"
    __table_args__ = (
        UniqueConstraint("user_id", "client_event_id", name="user_client_event_id"),
        Index("ix_behavioral_events_user_revision", "user_id", "sync_revision"),
        Index("ix_behavioral_events_user_type_occurred", "user_id", "event_type", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    client_event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    sync_revision: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="behavioral_events")


class SyncOperation(Base):
    """Idempotency ledger for sync push and guest migration requests."""

    __tablename__ = "sync_operations"
    __table_args__ = (
        UniqueConstraint("user_id", "operation_id", name="user_operation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    operation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="sync_operations")
