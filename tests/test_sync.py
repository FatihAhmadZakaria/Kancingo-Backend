"""Comprehensive tests for offline-first cloud synchronization, conflict resolution, and guest migration."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient


def _auth_a() -> dict[str, str]:
    return {"Authorization": "Bearer valid-token-user-a"}


def _auth_b() -> dict[str, str]:
    return {"Authorization": "Bearer valid-token-user-b"}


@pytest.mark.asyncio
async def test_initial_sync_incremental_pull_and_cross_device_restoration(
    app_client: AsyncClient,
) -> None:
    # 1. Empty initial pull
    empty_pull = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_a())
    assert empty_pull.status_code == 200
    assert empty_pull.json()["data"]["server_revision"] == 0
    assert empty_pull.json()["data"]["state"] is None

    # 2. Initial push from Device 1
    now_iso = datetime.now(timezone.utc).isoformat()
    push1 = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-initial-001",
            "base_revision": 0,
            "preferences": {"version": 1, "values": {"theme": "warm", "notifications": True}},
            "locker": {
                "version": 1,
                "protection_mode": "balanced",
                "starting_daily_limit_minutes": 90,
                "daily_time_bank_minutes": 90,
                "time_bank_used_minutes_today": 25,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 3,
                "unlocked_ranks": ["BRONZE", "SILVER"],
                "weekly_compliant_days": 5,
                "weekly_evaluated_days": 7,
                "focus_streak_days": 6,
            },
            "controlled_apps": [
                {"package_name": "com.instagram.android", "version": 1, "added_at": now_iso},
                {"package_name": "com.zhiliaoapp.musically", "version": 1, "added_at": now_iso},
            ],
            "daily_usage": [
                {
                    "date_key": "2026-12-26",
                    "total_minutes": 110,
                    "controlled_apps_minutes": 60,
                    "daily_limit_minutes": 90,
                    "is_compliant": True,
                }
            ],
        },
    )
    assert push1.status_code == 200
    d1 = push1.json()["data"]
    assert d1["idempotent_replay"] is False
    assert d1["server_revision"] == 1
    assert d1["current_level"] == 3
    assert d1["current_rank"] == "SILVER"

    # 3. Cross-device full restoration (since_revision=0)
    full_pull = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_a())
    assert full_pull.status_code == 200
    fp = full_pull.json()["data"]
    assert fp["is_initial_sync"] is True
    assert fp["server_revision"] == 1
    assert fp["state"]["protection_mode"] == "medium"
    assert fp["state"]["daily_time_bank_minutes"] == 90
    assert fp["state"]["current_level"] == 3
    assert len(fp["controlled_apps"]) == 2
    assert len(fp["daily_usage"]) == 1

    # 4. Incremental push adding one app -> incremental pull since_revision=1 returns ONLY delta
    push2 = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-delta-002",
            "base_revision": 1,
            "controlled_apps": [
                {"package_name": "com.google.android.youtube", "version": 1, "added_at": now_iso}
            ],
        },
    )
    assert push2.status_code == 200
    assert push2.json()["data"]["server_revision"] == 2

    delta_pull = await app_client.get("/api/v1/sync/pull?since_revision=1", headers=_auth_a())
    assert delta_pull.status_code == 200
    dp = delta_pull.json()["data"]
    assert dp["is_initial_sync"] is False
    assert dp["server_revision"] == 2
    assert [app["package_name"] for app in dp["controlled_apps"]] == ["com.google.android.youtube"]
    assert dp["daily_usage"] == []


@pytest.mark.asyncio
async def test_idempotent_retry_prevents_duplicate_records_and_side_effects(
    app_client: AsyncClient,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {
        "operation_id": "op-retry-001",
        "base_revision": 0,
        "behavioral_events": [
            {
                "client_event_id": "emg-unlock-001",
                "event_type": "emergency_unlock",
                "occurred_at": now_iso,
                "payload": {"package_name": "com.instagram.android", "duration_minutes": 10},
            }
        ],
    }

    first = await app_client.post("/api/v1/sync/push", headers=_auth_a(), json=payload)
    assert first.status_code == 200
    assert first.json()["data"]["idempotent_replay"] is False
    assert first.json()["data"]["accepted_events"] == ["emg-unlock-001"]

    # Network retry with identical operation_id -> idempotent replay, zero extra increments
    retry = await app_client.post("/api/v1/sync/push", headers=_auth_a(), json=payload)
    assert retry.status_code == 200
    assert retry.json()["data"]["idempotent_replay"] is True
    assert retry.json()["data"]["server_revision"] == first.json()["data"]["server_revision"]

    pull = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_a())
    assert pull.json()["data"]["state"]["emergency_unlock_count"] == 1
    assert len(pull.json()["data"]["behavioral_events"]) == 1


@pytest.mark.asyncio
async def test_punishment_deduplication_and_demotion_never_increases_daily_quota(
    app_client: AsyncClient,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()

    # Start at Level 5 (GOLD) with 60-minute daily Time Bank
    await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-setup-level5",
            "locker": {
                "version": 1,
                "protection_mode": "high",
                "starting_daily_limit_minutes": 90,
                "daily_time_bank_minutes": 60,
                "time_bank_used_minutes_today": 20,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 5,
                "unlocked_ranks": ["BRONZE", "SILVER", "GOLD"],
            },
        },
    )

    # Apply punishment demoting 1 level (5 -> 4)
    p1 = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-punish-first",
            "behavioral_events": [
                {
                    "client_event_id": "punish-stable-001",
                    "event_type": "punishment",
                    "occurred_at": now_iso,
                    "payload": {"severity": "MINOR", "level_drop": 1, "reason": "Emergency unlock"},
                }
            ],
        },
    )
    assert p1.status_code == 200
    assert p1.json()["data"]["current_level"] == 4
    assert p1.json()["data"]["current_rank"] == "SILVER"
    assert p1.json()["data"]["effective_time_bank_minutes"] == 60

    # Submit the SAME punishment_id inside a DIFFERENT operation_id (e.g., offline queue retry)
    p2 = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-punish-duplicate-retry",
            "behavioral_events": [
                {
                    "client_event_id": "punish-stable-001",
                    "event_type": "punishment",
                    "occurred_at": now_iso,
                    "payload": {"severity": "MINOR", "level_drop": 1, "reason": "Emergency unlock"},
                }
            ],
        },
    )
    assert p2.status_code == 200
    assert p2.json()["data"]["deduplicated_events"] == ["punish-stable-001"]
    # Must STILL be level 4 (NOT demoted twice to level 3!) and quota NEVER increased
    assert p2.json()["data"]["current_level"] == 4
    assert p2.json()["data"]["effective_time_bank_minutes"] == 60


@pytest.mark.asyncio
async def test_conflict_resolution_mode_change_preserves_level_and_deletion_tombstone_syncs(
    app_client: AsyncClient,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()

    # Push newer version 2 preferences, locker (level 6), and controlled app
    await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-v2-base",
            "preferences": {"version": 2, "values": {"language": "id"}},
            "locker": {
                "version": 2,
                "protection_mode": "light",
                "daily_time_bank_minutes": 75,
                "time_bank_used_minutes_today": 30,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 6,
                "unlocked_ranks": ["BRONZE", "SILVER", "GOLD"],
            },
            "controlled_apps": [
                {"package_name": "com.reddit.frontpage", "version": 2, "added_at": now_iso}
            ],
        },
    )

    # Stale offline device pushes version 1 preferences & locker -> must NOT overwrite v2
    stale = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-stale-v1",
            "preferences": {"version": 1, "values": {"language": "en"}},
            "locker": {
                "version": 1,
                "protection_mode": "high",
                "daily_time_bank_minutes": 180,
                "time_bank_used_minutes_today": 5,
                "time_bank_date_key": "2026-12-27",
            },
        },
    )
    assert stale.status_code == 200
    conflict_entities = {c["entity"] for c in stale.json()["data"]["conflicts"]}
    assert {"preferences", "locker"} <= conflict_entities

    # Change protection mode to custom (v3) and delete com.reddit.frontpage (v3 tombstone)
    mode_and_del = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "op-mode-and-delete",
            "locker": {
                "version": 3,
                "protection_mode": "custom",
                "daily_time_bank_minutes": 75,
                "time_bank_used_minutes_today": 10,  # Same day lower value must not decrease tracked 30m
                "time_bank_date_key": "2026-12-27",
            },
            "controlled_apps": [
                {
                    "package_name": "com.reddit.frontpage",
                    "version": 3,
                    "is_deleted": True,
                    "deleted_at": now_iso,
                }
            ],
        },
    )
    assert mode_and_del.status_code == 200
    # Mode change NEVER resets level 6 (GOLD)
    assert mode_and_del.json()["data"]["current_level"] == 6
    assert mode_and_del.json()["data"]["current_rank"] == "GOLD"

    # Pull verifies preferences stayed "id", usage stayed 30m (anti-inflation), and deletion tombstone synced
    pull = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_a())
    state = pull.json()["data"]["state"]
    assert state["preferences"] == {"language": "id"}
    assert state["protection_mode"] == "custom"
    assert state["time_bank_used_minutes_today"] == 30
    assert state["current_level"] == 6
    apps = pull.json()["data"]["controlled_apps"]
    assert len(apps) == 1
    assert apps[0]["package_name"] == "com.reddit.frontpage"
    assert apps[0]["is_deleted"] is True


@pytest.mark.asyncio
async def test_guest_migration_clean_conflict_detection_and_safe_merge(
    app_client: AsyncClient,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Clean migration into fresh User B account
    clean_resp = await app_client.post(
        "/api/v1/sync/guest-migration",
        headers=_auth_b(),
        json={
            "operation_id": "guest-mig-clean-001",
            "strategy": "detect_conflict_only",
            "locker": {
                "version": 1,
                "protection_mode": "medium",
                "daily_time_bank_minutes": 60,
                "time_bank_used_minutes_today": 15,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 2,
                "unlocked_ranks": ["BRONZE"],
            },
            "controlled_apps": [
                {"package_name": "com.instagram.android", "version": 1, "added_at": now_iso}
            ],
            "behavioral_events": [
                {
                    "client_event_id": "guest-ev-001",
                    "event_type": "level_progression",
                    "occurred_at": now_iso,
                    "payload": {"evaluation_id": "week_2026_W51", "to_level": 2},
                }
            ],
        },
    )
    assert clean_resp.status_code == 200
    assert clean_resp.json()["data"]["status"] == "migrated_cleanly"
    assert clean_resp.json()["data"]["migrated_apps_count"] == 1

    # 2. Second guest device tries to migrate into User B (which now has cloud data) with detect_conflict_only
    conflict_resp = await app_client.post(
        "/api/v1/sync/guest-migration",
        headers=_auth_b(),
        json={
            "operation_id": "guest-mig-detect-002",
            "strategy": "detect_conflict_only",
            "locker": {
                "version": 1,
                "protection_mode": "light",
                "daily_time_bank_minutes": 45,
                "time_bank_used_minutes_today": 25,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 4,
                "unlocked_ranks": ["BRONZE", "SILVER"],
            },
            "controlled_apps": [
                {"package_name": "com.instagram.android", "version": 1, "added_at": now_iso},
                {"package_name": "com.zhiliaoapp.musically", "version": 1, "added_at": now_iso},
            ],
            "behavioral_events": [
                {
                    "client_event_id": "guest-ev-001",  # Duplicate event ID
                    "event_type": "level_progression",
                    "occurred_at": now_iso,
                    "payload": {"evaluation_id": "week_2026_W51", "to_level": 2},
                }
            ],
        },
    )
    assert conflict_resp.status_code == 200
    assert conflict_resp.json()["data"]["status"] == "conflict_detected"
    summary = conflict_resp.json()["data"]["conflict_summary"]
    assert summary["cloud_level"] == 2
    assert summary["guest_level"] == 4

    # 3. User approves merge_non_destructive -> keeps stricter 45m limit, merges apps, deduplicates event
    merge_resp = await app_client.post(
        "/api/v1/sync/guest-migration",
        headers=_auth_b(),
        json={
            "operation_id": "guest-mig-merge-003",
            "strategy": "merge_non_destructive",
            "locker": {
                "version": 1,
                "protection_mode": "light",
                "daily_time_bank_minutes": 45,
                "time_bank_used_minutes_today": 25,
                "time_bank_date_key": "2026-12-27",
            },
            "progression": {
                "current_level": 4,
                "unlocked_ranks": ["BRONZE", "SILVER"],
            },
            "controlled_apps": [
                {"package_name": "com.instagram.android", "version": 1, "added_at": now_iso},
                {"package_name": "com.zhiliaoapp.musically", "version": 1, "added_at": now_iso},
            ],
            "behavioral_events": [
                {
                    "client_event_id": "guest-ev-001",
                    "event_type": "level_progression",
                    "occurred_at": now_iso,
                    "payload": {"evaluation_id": "week_2026_W51", "to_level": 2},
                }
            ],
        },
    )
    assert merge_resp.status_code == 200
    assert merge_resp.json()["data"]["status"] == "merged_safely"
    assert merge_resp.json()["data"]["migrated_apps_count"] == 1  # Only tiktok added; instagram deduplicated
    assert merge_resp.json()["data"]["deduplicated_events_count"] == 1

    pull_b = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_b())
    state_b = pull_b.json()["data"]["state"]
    assert state_b["daily_time_bank_minutes"] == 45  # Stricter limit preserved
    assert state_b["time_bank_used_minutes_today"] == 25
    assert state_b["current_level"] == 4
    assert "SILVER" in state_b["unlocked_ranks"]


@pytest.mark.asyncio
async def test_sync_data_is_strictly_isolated_between_users(app_client: AsyncClient) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "iso-user-a-001",
            "preferences": {"version": 1, "values": {"secret_pref": "only_for_user_a"}},
            "controlled_apps": [
                {"package_name": "com.usera.app", "version": 1, "added_at": now_iso}
            ],
        },
    )

    pull_b = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_b())
    assert pull_b.status_code == 200
    assert pull_b.json()["data"]["state"] is None
    assert pull_b.json()["data"]["controlled_apps"] == []


@pytest.mark.asyncio
async def test_time_bank_stacking_cap_and_repeated_sync_anti_inflation(
    app_client: AsyncClient,
) -> None:
    from app.policies.progression_rules import enforce_time_bank_stacking_cap

    # Stacking limit: unused carryover capped at maximum 1 daily allocation
    assert enforce_time_bank_stacking_cap(daily_allocation_minutes=60, carried_over_minutes=200) == 120
    assert enforce_time_bank_stacking_cap(daily_allocation_minutes=60, carried_over_minutes=20) == 80

    # Repeated same-version Time Bank syncs must never inflate daily_time_bank_minutes
    await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "tb-anti-inflate-1",
            "locker": {
                "version": 1,
                "protection_mode": "medium",
                "daily_time_bank_minutes": 60,
                "time_bank_used_minutes_today": 20,
                "time_bank_date_key": "2026-12-27",
            },
        },
    )
    second = await app_client.post(
        "/api/v1/sync/push",
        headers=_auth_a(),
        json={
            "operation_id": "tb-anti-inflate-2",
            "locker": {
                "version": 1,
                "protection_mode": "medium",
                "daily_time_bank_minutes": 180,
                "time_bank_used_minutes_today": 5,
                "time_bank_date_key": "2026-12-27",
            },
        },
    )
    assert second.status_code == 200
    assert second.json()["data"]["effective_time_bank_minutes"] == 60
    pull = await app_client.get("/api/v1/sync/pull?since_revision=0", headers=_auth_a())
    assert pull.json()["data"]["state"]["time_bank_used_minutes_today"] == 20

