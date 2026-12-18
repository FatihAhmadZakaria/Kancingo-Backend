"""User backend reference model (identity remains authoritative in Firebase Auth)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.ai_usage import AIUsageLog
    from app.models.exception_request import ExceptionRequest


class User(TimestampMixin, Base):
    """Lightweight backend reference record keyed by verified Firebase UID.

    User profiles, preferences, and protected app configurations stay in Firebase;
    Time Bank balances remain authoritative on Android.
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

    exception_requests: Mapped[list[ExceptionRequest]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    ai_usage_logs: Mapped[list[AIUsageLog]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

