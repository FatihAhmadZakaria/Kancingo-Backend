"""Add offline-first sync tables and idempotent permission verification metadata columns.

Revision ID: 20261227_0002
Revises: 20261215_0001
Create Date: 2026-12-27 00:00:00+00:00

Non-destructive migration:
- Preserves all existing `users`, `exception_requests`, `ai_usage_logs`, and legacy `evidence_photos` rows.
- Adds offline-first synchronization tables (`user_sync_states`, `controlled_apps`,
  `daily_usage_records`, `behavioral_events`, `sync_operations`).
- Extends `exception_requests` with nullable client correlation & sync revision columns.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261227_0002"
down_revision: Union[str, None] = "20261215_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # 1. Extend existing exception_requests non-destructively for client idempotency & sync pulls
    with op.batch_alter_table("exception_requests") as batch_op:
        batch_op.add_column(sa.Column("client_request_id", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("package_name", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("app_name", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("sync_revision", sa.BigInteger(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_exception_requests_user_client_request_id",
            ["user_id", "client_request_id"],
        )
        batch_op.create_index(
            "ix_exception_requests_user_revision",
            ["user_id", "sync_revision"],
            unique=False,
        )

    # 2. Per-user authoritative offline-first synchronization state
    op.create_table(
        "user_sync_states",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sync_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("preferences", _json_type(), nullable=False),
        sa.Column("preferences_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locker_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("protection_mode", sa.String(length=32), nullable=False, server_default="medium"),
        sa.Column("starting_daily_limit_minutes", sa.Integer(), nullable=True),
        sa.Column("daily_time_bank_minutes", sa.Integer(), nullable=True),
        sa.Column("time_bank_used_minutes_today", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("time_bank_date_key", sa.String(length=10), nullable=True),
        sa.Column("current_level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("highest_rank_achieved", sa.String(length=16), nullable=False, server_default="BRONZE"),
        sa.Column("unlocked_ranks", _json_type(), nullable=False),
        sa.Column("next_evaluation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_evaluation_ids", _json_type(), nullable=False),
        sa.Column("weekly_compliant_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("weekly_evaluated_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("focus_streak_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("emergency_unlock_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked_attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("guest_migrated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "current_level >= 1 AND current_level <= 10",
            name=op.f("ck_user_sync_states_current_level_range"),
        ),
        sa.CheckConstraint(
            "time_bank_used_minutes_today >= 0",
            name=op.f("ck_user_sync_states_time_bank_used_non_negative"),
        ),
        sa.CheckConstraint(
            "focus_streak_days >= 0",
            name=op.f("ck_user_sync_states_focus_streak_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sync_states_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sync_states")),
        sa.UniqueConstraint("user_id", name=op.f("uq_user_sync_states_user_id")),
    )
    op.create_index(op.f("ix_user_sync_states_user_id"), "user_sync_states", ["user_id"], unique=True)

    # 3. Synchronized App Locker controlled apps with deletion tombstones
    op.create_table(
        "controlled_apps",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("package_name", sa.String(length=255), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cooldown_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_controlled_apps_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_controlled_apps")),
        sa.UniqueConstraint("user_id", "package_name", name="uq_controlled_apps_user_package_name"),
    )
    op.create_index(op.f("ix_controlled_apps_user_id"), "controlled_apps", ["user_id"], unique=False)
    op.create_index(
        "ix_controlled_apps_user_revision",
        "controlled_apps",
        ["user_id", "sync_revision"],
        unique=False,
    )

    # 4. Deduplicated daily screen time & compliance records
    op.create_table(
        "daily_usage_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("date_key", sa.String(length=10), nullable=False),
        sa.Column("total_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("controlled_apps_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("daily_limit_minutes", sa.Integer(), nullable=True),
        sa.Column("is_compliant", sa.Boolean(), nullable=True),
        sa.Column("sync_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "total_minutes >= 0",
            name=op.f("ck_daily_usage_records_total_minutes_non_negative"),
        ),
        sa.CheckConstraint(
            "controlled_apps_minutes >= 0",
            name=op.f("ck_daily_usage_records_controlled_apps_minutes_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_daily_usage_records_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_daily_usage_records")),
        sa.UniqueConstraint("user_id", "date_key", name="uq_daily_usage_records_user_date_key"),
    )
    op.create_index(
        op.f("ix_daily_usage_records_user_id"), "daily_usage_records", ["user_id"], unique=False
    )
    op.create_index(
        "ix_daily_usage_records_user_revision",
        "daily_usage_records",
        ["user_id", "sync_revision"],
        unique=False,
    )

    # 5. Immutable deduplicated behavioral events (punishments, level progressions, emergency unlocks)
    op.create_table(
        "behavioral_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("client_event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", _json_type(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sync_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_behavioral_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_behavioral_events")),
        sa.UniqueConstraint(
            "user_id", "client_event_id", name="uq_behavioral_events_user_client_event_id"
        ),
    )
    op.create_index(
        op.f("ix_behavioral_events_user_id"), "behavioral_events", ["user_id"], unique=False
    )
    op.create_index(
        "ix_behavioral_events_user_revision",
        "behavioral_events",
        ["user_id", "sync_revision"],
        unique=False,
    )
    op.create_index(
        "ix_behavioral_events_user_type_occurred",
        "behavioral_events",
        ["user_id", "event_type", "occurred_at"],
        unique=False,
    )

    # 6. Sync operation idempotency ledger
    op.create_table(
        "sync_operations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("operation_id", sa.String(length=128), nullable=False),
        sa.Column("operation_type", sa.String(length=32), nullable=False),
        sa.Column("response_payload", _json_type(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_sync_operations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_operations")),
        sa.UniqueConstraint(
            "user_id", "operation_id", name="uq_sync_operations_user_operation_id"
        ),
    )
    op.create_index(op.f("ix_sync_operations_user_id"), "sync_operations", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_operations_user_id"), table_name="sync_operations")
    op.drop_table("sync_operations")

    op.drop_index("ix_behavioral_events_user_type_occurred", table_name="behavioral_events")
    op.drop_index("ix_behavioral_events_user_revision", table_name="behavioral_events")
    op.drop_index(op.f("ix_behavioral_events_user_id"), table_name="behavioral_events")
    op.drop_table("behavioral_events")

    op.drop_index("ix_daily_usage_records_user_revision", table_name="daily_usage_records")
    op.drop_index(op.f("ix_daily_usage_records_user_id"), table_name="daily_usage_records")
    op.drop_table("daily_usage_records")

    op.drop_index("ix_controlled_apps_user_revision", table_name="controlled_apps")
    op.drop_index(op.f("ix_controlled_apps_user_id"), table_name="controlled_apps")
    op.drop_table("controlled_apps")

    op.drop_index(op.f("ix_user_sync_states_user_id"), table_name="user_sync_states")
    op.drop_table("user_sync_states")

    with op.batch_alter_table("exception_requests") as batch_op:
        batch_op.drop_index("ix_exception_requests_user_revision")
        batch_op.drop_constraint("uq_exception_requests_user_client_request_id", type_="unique")
        batch_op.drop_column("sync_revision")
        batch_op.drop_column("app_name")
        batch_op.drop_column("package_name")
        batch_op.drop_column("client_request_id")
