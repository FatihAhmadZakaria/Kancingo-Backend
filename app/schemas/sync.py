"""Pydantic v2 schemas for offline-first synchronization and guest data migration."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.policies.progression_rules import (
    GLOBAL_MAX_LEVEL,
    GLOBAL_MIN_LEVEL,
    normalize_protection_mode,
)
from app.schemas.permission import PermissionRequestResponse

_DATE_KEY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PreferencesSyncPayload(BaseModel):
    version: int = Field(ge=1)
    values: dict[str, Any] = Field(default_factory=dict)


class LockerTimeBankSyncPayload(BaseModel):
    version: int = Field(ge=1)
    protection_mode: str = "medium"
    starting_daily_limit_minutes: int | None = Field(default=None, ge=15, le=1440)
    daily_time_bank_minutes: int | None = Field(default=None, ge=15, le=1440)
    time_bank_used_minutes_today: int = Field(default=0, ge=0, le=1440)
    time_bank_date_key: str | None = None
    carried_over_minutes: int = Field(default=0, ge=0, le=1440)

    @field_validator("protection_mode")
    @classmethod
    def _validate_mode(cls, value: str) -> str:
        return normalize_protection_mode(value).value

    @field_validator("time_bank_date_key")
    @classmethod
    def _validate_date_key(cls, value: str | None) -> str | None:
        if value is not None and not _DATE_KEY_RE.match(value):
            raise ValueError("time_bank_date_key must follow YYYY-MM-DD format.")
        return value


class ControlledAppMutation(BaseModel):
    package_name: str = Field(min_length=2, max_length=255)
    version: int = Field(default=1, ge=1)
    added_at: datetime | None = None
    cooldown_ends_at: datetime | None = None
    is_deleted: bool = False
    deleted_at: datetime | None = None


class DailyUsageMutation(BaseModel):
    date_key: str
    total_minutes: int = Field(default=0, ge=0, le=1440)
    controlled_apps_minutes: int = Field(default=0, ge=0, le=1440)
    daily_limit_minutes: int | None = Field(default=None, ge=15, le=1440)
    is_compliant: bool | None = None

    @field_validator("date_key")
    @classmethod
    def _validate_date_key(cls, value: str) -> str:
        if not _DATE_KEY_RE.match(value):
            raise ValueError("date_key must follow YYYY-MM-DD format.")
        return value


class BehavioralEventMutation(BaseModel):
    client_event_id: str = Field(min_length=1, max_length=128)
    event_type: Literal[
        "punishment",
        "level_progression",
        "emergency_unlock",
        "cooldown_started",
        "cooldown_expired",
        "permission_meta",
        "outbox_event",
    ]
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class ProgressionSnapshotPayload(BaseModel):
    current_level: int = Field(ge=GLOBAL_MIN_LEVEL, le=GLOBAL_MAX_LEVEL)
    unlocked_ranks: list[str] = Field(default_factory=lambda: ["BRONZE"])
    next_evaluation_at: datetime | None = None
    processed_evaluation_ids: list[str] = Field(default_factory=list)
    weekly_compliant_days: int = Field(default=0, ge=0, le=7)
    weekly_evaluated_days: int = Field(default=0, ge=0, le=7)
    focus_streak_days: int = Field(default=0, ge=0, le=3650)
    blocked_attempt_count: int = Field(default=0, ge=0)


class SyncPushRequest(BaseModel):
    operation_id: str = Field(min_length=4, max_length=128)
    base_revision: int = Field(default=0, ge=0)
    preferences: PreferencesSyncPayload | None = None
    locker: LockerTimeBankSyncPayload | None = None
    progression: ProgressionSnapshotPayload | None = None
    controlled_apps: list[ControlledAppMutation] = Field(default_factory=list, max_length=200)
    daily_usage: list[DailyUsageMutation] = Field(default_factory=list, max_length=120)
    behavioral_events: list[BehavioralEventMutation] = Field(default_factory=list, max_length=200)


class SyncConflictItem(BaseModel):
    entity: str
    identifier: str
    reason: str
    server_version: int | None = None
    client_version: int | None = None


class SyncPushResponse(BaseModel):
    operation_id: str
    idempotent_replay: bool = False
    server_revision: int
    accepted_events: list[str] = Field(default_factory=list)
    deduplicated_events: list[str] = Field(default_factory=list)
    conflicts: list[SyncConflictItem] = Field(default_factory=list)
    effective_time_bank_minutes: int | None = None
    current_level: int
    current_rank: str


class ControlledAppResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    package_name: str
    added_at: datetime
    cooldown_ends_at: datetime | None = None
    version: int
    is_deleted: bool
    deleted_at: datetime | None = None
    sync_revision: int


class DailyUsageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    date_key: str
    total_minutes: int
    controlled_apps_minutes: int
    daily_limit_minutes: int | None = None
    is_compliant: bool | None = None
    sync_revision: int


class BehavioralEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    client_event_id: str
    event_type: str
    payload: dict[str, Any]
    occurred_at: datetime
    sync_revision: int


class UserSyncStateResponse(BaseModel):
    sync_revision: int
    preferences: dict[str, Any]
    preferences_version: int
    locker_version: int
    protection_mode: str
    starting_daily_limit_minutes: int | None = None
    daily_time_bank_minutes: int | None = None
    time_bank_used_minutes_today: int
    time_bank_date_key: str | None = None
    current_level: int
    current_rank: str
    highest_rank_achieved: str
    unlocked_ranks: list[str]
    next_evaluation_at: datetime | None = None
    processed_evaluation_ids: list[str]
    weekly_compliant_days: int
    weekly_evaluated_days: int
    focus_streak_days: int
    emergency_unlock_count: int
    blocked_attempt_count: int
    updated_at: datetime


class SyncPullResponse(BaseModel):
    server_revision: int
    is_initial_sync: bool
    state: UserSyncStateResponse | None = None
    controlled_apps: list[ControlledAppResponse] = Field(default_factory=list)
    daily_usage: list[DailyUsageResponse] = Field(default_factory=list)
    behavioral_events: list[BehavioralEventResponse] = Field(default_factory=list)
    permission_history: list[PermissionRequestResponse] = Field(default_factory=list)


class GuestMigrationRequest(BaseModel):
    operation_id: str = Field(min_length=4, max_length=128)
    strategy: Literal[
        "detect_conflict_only",
        "merge_non_destructive",
        "keep_existing_cloud",
    ] = "detect_conflict_only"
    preferences: PreferencesSyncPayload | None = None
    locker: LockerTimeBankSyncPayload | None = None
    progression: ProgressionSnapshotPayload | None = None
    controlled_apps: list[ControlledAppMutation] = Field(default_factory=list, max_length=200)
    daily_usage: list[DailyUsageMutation] = Field(default_factory=list, max_length=120)
    behavioral_events: list[BehavioralEventMutation] = Field(default_factory=list, max_length=200)


class GuestMigrationConflictSummary(BaseModel):
    cloud_level: int
    guest_level: int
    cloud_controlled_apps_count: int
    guest_controlled_apps_count: int
    cloud_daily_time_bank_minutes: int | None = None
    guest_daily_time_bank_minutes: int | None = None


class GuestMigrationResponse(BaseModel):
    operation_id: str
    idempotent_replay: bool = False
    status: Literal[
        "migrated_cleanly",
        "conflict_detected",
        "merged_safely",
        "kept_existing_cloud",
        "no_guest_data",
    ]
    server_revision: int
    migrated_apps_count: int = 0
    migrated_events_count: int = 0
    deduplicated_events_count: int = 0
    conflict_summary: GuestMigrationConflictSummary | None = None
