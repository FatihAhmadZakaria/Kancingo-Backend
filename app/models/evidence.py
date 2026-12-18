"""Evidence photo metadata model (binary files are stored on private filesystem, never in DB)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, utc_now

if TYPE_CHECKING:
    from app.models.exception_request import ExceptionRequest


class EvidencePhoto(Base):
    """Metadata pointing to a private UUID-named evidence photo file."""

    __tablename__ = "evidence_photos"
    __table_args__ = (CheckConstraint("file_size > 0", name="file_size_positive"),)

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("exception_requests.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    storage_filename: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    mime_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    file_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        index=True,
        nullable=False,
    )

    exception_request: Mapped[ExceptionRequest] = relationship(back_populates="evidence")

