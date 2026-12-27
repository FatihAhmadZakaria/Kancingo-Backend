"""Offline-first cloud synchronization and guest migration service.

Implements:
- Monotonic server-authoritative `sync_revision` cursors (independent of Android device clock)
- Idempotent batch push via `sync_operations` ledger + stable client IDs
- Category-specific conflict resolution:
  * Preferences: version-based LWW
  * Locker & Global Time Bank: version-based + anti-inflation + 1-daily-allocation stacking cap
  * Controlled Apps: per-package version + deletion tombstones
  * Daily Usage: deduplicated by date_key, conservative usage preservation
  * Behavioral Events (punishments, level progressions, emergency unlocks): immutable stable IDs
- Guest-to-authenticated account migration without silently overwriting existing cloud data
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utc_now
from app.models.sync import (
    BehavioralEvent,
    ControlledApp,
    DailyUsageRecord,
    SyncOperation,
    UserSyncState,
)
from app.models.user import User
from app.policies.progression_rules import (
    GLOBAL_MIN_LEVEL,
    MIN_DAILY_TIME_BANK_MINUTES,
    clamp_level,
    enforce_time_bank_stacking_cap,
    highest_rank,
    merge_unlocked_ranks,
    normalize_protection_mode,
    rank_for_level,
)
from app.repositories.permission_repository import PermissionRepository
from app.repositories.sync_repository import SyncRepository
from app.schemas.permission import PermissionRequestResponse
from app.schemas.sync import (
    BehavioralEventMutation,
    BehavioralEventResponse,
    ControlledAppMutation,
    ControlledAppResponse,
    DailyUsageMutation,
    DailyUsageResponse,
    GuestMigrationConflictSummary,
    GuestMigrationRequest,
    GuestMigrationResponse,
    SyncConflictItem,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
    UserSyncStateResponse,
)


class SyncService:
    """Coordinates offline-first cloud synchronization, backup, restoration, and guest migration."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sync_repo = SyncRepository(session)
        self._permission_repo = PermissionRepository(session)

    async def push_changes(
        self,
        *,
        user: User,
        payload: SyncPushRequest,
    ) -> SyncPushResponse:
        """Apply a retry-safe, idempotent batch of offline client changes."""
        existing_op = await self._sync_repo.get_sync_operation(
            user_id=user.id,
            operation_id=payload.operation_id,
        )
        if existing_op is not None:
            replayed = SyncPushResponse.model_validate(existing_op.response_payload)
            return replayed.model_copy(update={"idempotent_replay": True})

        state = await self._sync_repo.get_or_create_sync_state(user.id)
        next_revision = state.sync_revision + 1
        mutated = False
        conflicts: list[SyncConflictItem] = []
        accepted_events: list[str] = []
        deduplicated_events: list[str] = []

        # 1. User Preferences (Version-based Last-Write-Wins)
        if payload.preferences is not None:
            if payload.preferences.version > state.preferences_version or (
                payload.preferences.version == state.preferences_version
                and state.preferences_version == 0
            ):
                state.preferences = dict(payload.preferences.values)
                state.preferences_version = payload.preferences.version
                mutated = True
            elif payload.preferences.version < state.preferences_version:
                conflicts.append(
                    SyncConflictItem(
                        entity="preferences",
                        identifier="user_preferences",
                        reason="Stale offline preferences version; newer cloud preferences preserved.",
                        server_version=state.preferences_version,
                        client_version=payload.preferences.version,
                    )
                )

        # 2. Locker Mode & Global Time Bank (Anti-Inflation + Mode Independence)
        if payload.locker is not None:
            locker = payload.locker
            if locker.version < state.locker_version:
                conflicts.append(
                    SyncConflictItem(
                        entity="locker",
                        identifier="locker_time_bank",
                        reason="Stale offline locker/Time Bank version; newer cloud state preserved.",
                        server_version=state.locker_version,
                        client_version=locker.version,
                    )
                )
            else:
                # Changing protection mode MUST NEVER reset behavioral progression or level
                state.protection_mode = normalize_protection_mode(locker.protection_mode).value
                state.locker_version = locker.version

                if locker.starting_daily_limit_minutes is not None:
                    if state.starting_daily_limit_minutes is None:
                        state.starting_daily_limit_minutes = max(
                            MIN_DAILY_TIME_BANK_MINUTES,
                            locker.starting_daily_limit_minutes,
                        )
                    else:
                        state.starting_daily_limit_minutes = max(
                            state.starting_daily_limit_minutes,
                            locker.starting_daily_limit_minutes,
                        )

                if locker.daily_time_bank_minutes is not None:
                    # Enforce single global Time Bank stacking limit (max 1 daily allocation cap)
                    capped_limit = enforce_time_bank_stacking_cap(
                        daily_allocation_minutes=locker.daily_time_bank_minutes,
                        carried_over_minutes=0,
                    )
                    assert capped_limit is not None
                    if state.daily_time_bank_minutes is None:
                        state.daily_time_bank_minutes = capped_limit
                    elif locker.version > state.locker_version:
                        state.daily_time_bank_minutes = capped_limit
                    else:
                        # Same version retry: never inflate Time Bank balance
                        state.daily_time_bank_minutes = min(
                            state.daily_time_bank_minutes,
                            capped_limit,
                        )

                # Daily usage tracking: advance date cleanly; on same date never decrease usage
                if locker.time_bank_date_key is not None:
                    if state.time_bank_date_key is None or locker.time_bank_date_key > state.time_bank_date_key:
                        state.time_bank_date_key = locker.time_bank_date_key
                        state.time_bank_used_minutes_today = locker.time_bank_used_minutes_today
                    elif locker.time_bank_date_key == state.time_bank_date_key:
                        state.time_bank_used_minutes_today = max(
                            state.time_bank_used_minutes_today,
                            locker.time_bank_used_minutes_today,
                        )
                mutated = True

        # 3. Controlled Apps (Upserts + Deletion Tombstones)
        for app_mut in payload.controlled_apps:
            changed, conflict = await self._apply_controlled_app(
                user=user,
                mutation=app_mut,
                next_revision=next_revision,
            )
            if changed:
                mutated = True
            if conflict is not None:
                conflicts.append(conflict)

        # 4. Daily Usage Snapshots (Deduplicated by date_key)
        for usage_mut in payload.daily_usage:
            changed = await self._apply_daily_usage(
                user=user,
                mutation=usage_mut,
                next_revision=next_revision,
            )
            if changed:
                mutated = True

        # 5. Global Progression Metadata Snapshot (non-destructive merge of unlocked ranks & eval IDs)
        if payload.progression is not None:
            prog = payload.progression
            merged_evals = sorted(
                set(state.processed_evaluation_ids or []).union(prog.processed_evaluation_ids)
            )
            if merged_evals != (state.processed_evaluation_ids or []):
                state.processed_evaluation_ids = merged_evals
                mutated = True

            # Only advance level from snapshot when no higher-precedence punishment lowered it,
            # and always keep unlocked ranks monotonic
            if prog.current_level != state.current_level and not payload.behavioral_events:
                state.current_level = clamp_level(prog.current_level)
                mutated = True

            merged_ranks = merge_unlocked_ranks(
                state.unlocked_ranks or [],
                prog.unlocked_ranks,
                current_level=state.current_level,
            )
            state.unlocked_ranks = merged_ranks
            state.highest_rank_achieved = highest_rank(merged_ranks, state.current_level)
            if prog.next_evaluation_at is not None:
                state.next_evaluation_at = prog.next_evaluation_at
            state.weekly_compliant_days = max(state.weekly_compliant_days, prog.weekly_compliant_days)
            state.weekly_evaluated_days = max(state.weekly_evaluated_days, prog.weekly_evaluated_days)
            state.focus_streak_days = prog.focus_streak_days
            state.blocked_attempt_count = max(
                state.blocked_attempt_count,
                prog.blocked_attempt_count,
            )
            mutated = True

        # 6. Immutable Behavioral Events (Punishments, Level Progressions, Emergency Unlocks)
        for event_mut in payload.behavioral_events:
            applied = await self._apply_behavioral_event(
                user=user,
                state=state,
                mutation=event_mut,
                next_revision=next_revision,
            )
            if applied:
                accepted_events.append(event_mut.client_event_id)
                mutated = True
            else:
                deduplicated_events.append(event_mut.client_event_id)

        if mutated:
            state.sync_revision = next_revision

        response = SyncPushResponse(
            operation_id=payload.operation_id,
            idempotent_replay=False,
            server_revision=state.sync_revision,
            accepted_events=accepted_events,
            deduplicated_events=deduplicated_events,
            conflicts=conflicts,
            effective_time_bank_minutes=state.daily_time_bank_minutes,
            current_level=state.current_level,
            current_rank=rank_for_level(state.current_level).value,
        )

        self._sync_repo.add_sync_operation(
            SyncOperation(
                user_id=user.id,
                operation_id=payload.operation_id,
                operation_type="push",
                response_payload=response.model_dump(mode="json"),
            )
        )
        await self._session.commit()
        return response

    async def pull_changes(
        self,
        *,
        user: User,
        since_revision: int = 0,
    ) -> SyncPullResponse:
        """Download initial full cloud backup (since_revision=0) or incremental delta."""
        state = await self._sync_repo.get_sync_state(user.id)
        is_initial = since_revision <= 0

        if state is None:
            return SyncPullResponse(
                server_revision=0,
                is_initial_sync=is_initial,
                state=None,
                controlled_apps=[],
                daily_usage=[],
                behavioral_events=[],
                permission_history=[],
            )

        apps = await self._sync_repo.list_controlled_apps(
            user_id=user.id,
            since_revision=since_revision,
            include_deleted=True,
        )
        daily = await self._sync_repo.list_daily_usage(
            user_id=user.id,
            since_revision=since_revision,
        )
        events = await self._sync_repo.list_behavioral_events(
            user_id=user.id,
            since_revision=since_revision,
        )
        permissions = await self._permission_repo.list_since_revision(
            user_id=user.id,
            since_revision=since_revision,
        )

        include_state = is_initial or state.sync_revision > since_revision
        state_dto = self._to_state_response(state) if include_state else None

        return SyncPullResponse(
            server_revision=state.sync_revision,
            is_initial_sync=is_initial,
            state=state_dto,
            controlled_apps=[ControlledAppResponse.model_validate(item) for item in apps],
            daily_usage=[DailyUsageResponse.model_validate(item) for item in daily],
            behavioral_events=[BehavioralEventResponse.model_validate(item) for item in events],
            permission_history=[
                PermissionRequestResponse.model_validate(item) for item in permissions
            ],
        )

    async def migrate_guest_data(
        self,
        *,
        user: User,
        payload: GuestMigrationRequest,
    ) -> GuestMigrationResponse:
        """Migrate offline Guest Mode data into an authenticated cloud account safely.

        Never silently overwrites existing cloud data when `strategy == detect_conflict_only`.
        Prevents duplicate records and preserves stricter Time Bank limits on merge.
        """
        existing_op = await self._sync_repo.get_sync_operation(
            user_id=user.id,
            operation_id=payload.operation_id,
        )
        if existing_op is not None:
            replayed = GuestMigrationResponse.model_validate(existing_op.response_payload)
            return replayed.model_copy(update={"idempotent_replay": True})

        has_guest_data = bool(
            payload.controlled_apps
            or payload.daily_usage
            or payload.behavioral_events
            or (payload.locker and payload.locker.daily_time_bank_minutes is not None)
            or (payload.preferences and payload.preferences.values)
            or (
                payload.progression
                and (
                    payload.progression.current_level > GLOBAL_MIN_LEVEL
                    or payload.progression.blocked_attempt_count > 0
                )
            )
        )

        state = await self._sync_repo.get_or_create_sync_state(user.id)
        existing_apps = await self._sync_repo.list_controlled_apps(
            user_id=user.id,
            since_revision=0,
            include_deleted=False,
        )
        existing_events = await self._sync_repo.list_behavioral_events(
            user_id=user.id,
            since_revision=0,
            limit=1,
        )

        if not has_guest_data:
            return GuestMigrationResponse(
                operation_id=payload.operation_id,
                idempotent_replay=False,
                status="no_guest_data",
                server_revision=state.sync_revision,
            )

        has_cloud_progress = bool(
            existing_apps
            or existing_events
            or state.daily_time_bank_minutes is not None
            or state.current_level > GLOBAL_MIN_LEVEL
            or state.emergency_unlock_count > 0
        )

        guest_level = payload.progression.current_level if payload.progression else GLOBAL_MIN_LEVEL
        guest_apps_active = [a for a in payload.controlled_apps if not a.is_deleted]
        guest_limit = payload.locker.daily_time_bank_minutes if payload.locker else None

        if has_cloud_progress and payload.strategy == "detect_conflict_only":
            # Do NOT record as a permanent completed migration so user can re-submit with a chosen strategy
            return GuestMigrationResponse(
                operation_id=payload.operation_id,
                idempotent_replay=False,
                status="conflict_detected",
                server_revision=state.sync_revision,
                conflict_summary=GuestMigrationConflictSummary(
                    cloud_level=state.current_level,
                    guest_level=guest_level,
                    cloud_controlled_apps_count=len(existing_apps),
                    guest_controlled_apps_count=len(guest_apps_active),
                    cloud_daily_time_bank_minutes=state.daily_time_bank_minutes,
                    guest_daily_time_bank_minutes=guest_limit,
                ),
            )

        if has_cloud_progress and payload.strategy == "keep_existing_cloud":
            state.guest_migrated_at = utc_now()
            response = GuestMigrationResponse(
                operation_id=payload.operation_id,
                idempotent_replay=False,
                status="kept_existing_cloud",
                server_revision=state.sync_revision,
            )
            self._sync_repo.add_sync_operation(
                SyncOperation(
                    user_id=user.id,
                    operation_id=payload.operation_id,
                    operation_type="guest_migration",
                    response_payload=response.model_dump(mode="json"),
                )
            )
            await self._session.commit()
            return response

        # Either clean migration (cloud empty) OR merge_non_destructive
        next_revision = state.sync_revision + 1
        migrated_apps = 0
        migrated_events = 0
        deduplicated_events = 0

        if payload.preferences and payload.preferences.values:
            merged_prefs = dict(payload.preferences.values)
            if has_cloud_progress:
                merged_prefs.update(state.preferences or {})
            state.preferences = merged_prefs
            state.preferences_version = max(state.preferences_version, payload.preferences.version) + 1

        if payload.locker is not None:
            if not has_cloud_progress:
                state.protection_mode = normalize_protection_mode(
                    payload.locker.protection_mode
                ).value
            if payload.locker.starting_daily_limit_minutes is not None:
                candidates_start = [
                    v
                    for v in (
                        state.starting_daily_limit_minutes,
                        payload.locker.starting_daily_limit_minutes,
                    )
                    if v is not None
                ]
                state.starting_daily_limit_minutes = max(candidates_start)
            if payload.locker.daily_time_bank_minutes is not None:
                # Preserve stricter (lower) daily limit on merge; never silently inflate Time Bank
                candidates_limit = [
                    v
                    for v in (
                        state.daily_time_bank_minutes,
                        max(MIN_DAILY_TIME_BANK_MINUTES, payload.locker.daily_time_bank_minutes),
                    )
                    if v is not None
                ]
                state.daily_time_bank_minutes = min(candidates_limit)
            if payload.locker.time_bank_date_key is not None:
                if state.time_bank_date_key == payload.locker.time_bank_date_key:
                    state.time_bank_used_minutes_today = max(
                        state.time_bank_used_minutes_today,
                        payload.locker.time_bank_used_minutes_today,
                    )
                elif (
                    state.time_bank_date_key is None
                    or payload.locker.time_bank_date_key > state.time_bank_date_key
                ):
                    state.time_bank_date_key = payload.locker.time_bank_date_key
                    state.time_bank_used_minutes_today = payload.locker.time_bank_used_minutes_today
            state.locker_version = max(state.locker_version, payload.locker.version) + 1

        if payload.progression is not None:
            merged_level = (
                max(state.current_level, payload.progression.current_level)
                if has_cloud_progress
                else payload.progression.current_level
            )
            state.current_level = clamp_level(merged_level)
            merged_ranks = merge_unlocked_ranks(
                state.unlocked_ranks or [],
                payload.progression.unlocked_ranks,
                current_level=state.current_level,
            )
            state.unlocked_ranks = merged_ranks
            state.highest_rank_achieved = highest_rank(merged_ranks, state.current_level)
            state.processed_evaluation_ids = sorted(
                set(state.processed_evaluation_ids or []).union(
                    payload.progression.processed_evaluation_ids
                )
            )
            state.weekly_compliant_days = max(
                state.weekly_compliant_days, payload.progression.weekly_compliant_days
            )
            state.weekly_evaluated_days = max(
                state.weekly_evaluated_days, payload.progression.weekly_evaluated_days
            )
            state.focus_streak_days = max(
                state.focus_streak_days, payload.progression.focus_streak_days
            )
            state.blocked_attempt_count = (
                state.blocked_attempt_count + payload.progression.blocked_attempt_count
                if has_cloud_progress
                else payload.progression.blocked_attempt_count
            )

        for app_mut in guest_apps_active:
            existing_app = await self._sync_repo.get_controlled_app(
                user_id=user.id,
                package_name=app_mut.package_name,
            )
            if existing_app is None:
                self._sync_repo.add_controlled_app(
                    ControlledApp(
                        user_id=user.id,
                        package_name=app_mut.package_name,
                        added_at=app_mut.added_at or utc_now(),
                        cooldown_ends_at=app_mut.cooldown_ends_at,
                        version=app_mut.version,
                        is_deleted=False,
                        sync_revision=next_revision,
                    )
                )
                migrated_apps += 1

        for usage_mut in payload.daily_usage:
            await self._apply_daily_usage(
                user=user,
                mutation=usage_mut,
                next_revision=next_revision,
            )

        for event_mut in payload.behavioral_events:
            applied = await self._apply_behavioral_event(
                user=user,
                state=state,
                mutation=event_mut,
                next_revision=next_revision,
            )
            if applied:
                migrated_events += 1
            else:
                deduplicated_events += 1

        state.sync_revision = next_revision
        state.guest_migrated_at = utc_now()

        final_status = "merged_safely" if has_cloud_progress else "migrated_cleanly"
        response = GuestMigrationResponse(
            operation_id=payload.operation_id,
            idempotent_replay=False,
            status=final_status,
            server_revision=state.sync_revision,
            migrated_apps_count=migrated_apps,
            migrated_events_count=migrated_events,
            deduplicated_events_count=deduplicated_events,
        )
        self._sync_repo.add_sync_operation(
            SyncOperation(
                user_id=user.id,
                operation_id=payload.operation_id,
                operation_type="guest_migration",
                response_payload=response.model_dump(mode="json"),
            )
        )
        await self._session.commit()
        return response

    async def _apply_controlled_app(
        self,
        *,
        user: User,
        mutation: ControlledAppMutation,
        next_revision: int,
    ) -> tuple[bool, SyncConflictItem | None]:
        existing = await self._sync_repo.get_controlled_app(
            user_id=user.id,
            package_name=mutation.package_name,
        )
        now = utc_now()
        if existing is None:
            self._sync_repo.add_controlled_app(
                ControlledApp(
                    user_id=user.id,
                    package_name=mutation.package_name,
                    added_at=mutation.added_at or now,
                    cooldown_ends_at=mutation.cooldown_ends_at,
                    version=mutation.version,
                    is_deleted=mutation.is_deleted,
                    deleted_at=(mutation.deleted_at or now) if mutation.is_deleted else None,
                    sync_revision=next_revision,
                )
            )
            return True, None

        if mutation.version < existing.version:
            return False, SyncConflictItem(
                entity="controlled_app",
                identifier=mutation.package_name,
                reason="Stale offline controlled_app version; newer cloud record preserved.",
                server_version=existing.version,
                client_version=mutation.version,
            )

        existing.version = mutation.version
        existing.is_deleted = mutation.is_deleted
        existing.deleted_at = (mutation.deleted_at or now) if mutation.is_deleted else None
        if mutation.cooldown_ends_at is not None:
            existing.cooldown_ends_at = mutation.cooldown_ends_at
        elif not mutation.is_deleted:
            existing.cooldown_ends_at = None
        existing.sync_revision = next_revision
        return True, None

    async def _apply_daily_usage(
        self,
        *,
        user: User,
        mutation: DailyUsageMutation,
        next_revision: int,
    ) -> bool:
        existing = await self._sync_repo.get_daily_usage(
            user_id=user.id,
            date_key=mutation.date_key,
        )
        if existing is None:
            self._sync_repo.add_daily_usage(
                DailyUsageRecord(
                    user_id=user.id,
                    date_key=mutation.date_key,
                    total_minutes=mutation.total_minutes,
                    controlled_apps_minutes=mutation.controlled_apps_minutes,
                    daily_limit_minutes=mutation.daily_limit_minutes,
                    is_compliant=mutation.is_compliant,
                    sync_revision=next_revision,
                )
            )
            return True

        # Deduplicate & keep conservative maximum tracked usage so offline stale writes don't lose minutes
        new_total = max(existing.total_minutes, mutation.total_minutes)
        new_controlled = max(existing.controlled_apps_minutes, mutation.controlled_apps_minutes)
        changed = (
            new_total != existing.total_minutes
            or new_controlled != existing.controlled_apps_minutes
            or (mutation.daily_limit_minutes is not None and existing.daily_limit_minutes is None)
        )
        existing.total_minutes = new_total
        existing.controlled_apps_minutes = new_controlled
        if existing.daily_limit_minutes is None and mutation.daily_limit_minutes is not None:
            existing.daily_limit_minutes = mutation.daily_limit_minutes
        if existing.daily_limit_minutes is not None:
            existing.is_compliant = existing.controlled_apps_minutes <= existing.daily_limit_minutes
        elif mutation.is_compliant is not None:
            existing.is_compliant = mutation.is_compliant

        if changed:
            existing.sync_revision = next_revision
        return changed

    async def _apply_behavioral_event(
        self,
        *,
        user: User,
        state: UserSyncState,
        mutation: BehavioralEventMutation,
        next_revision: int,
    ) -> bool:
        """Persist immutable behavioral event idempotently by (user_id, client_event_id)."""
        existing = await self._sync_repo.get_behavioral_event(
            user_id=user.id,
            client_event_id=mutation.client_event_id,
        )
        if existing is not None:
            return False

        self._sync_repo.add_behavioral_event(
            BehavioralEvent(
                user_id=user.id,
                client_event_id=mutation.client_event_id,
                event_type=mutation.event_type,
                payload=dict(mutation.payload),
                occurred_at=mutation.occurred_at,
                sync_revision=next_revision,
            )
        )

        # Apply domain state transitions strictly once per unique client_event_id
        if mutation.event_type == "punishment":
            # Immediate demotion: apply delta or explicit target level without increasing Time Bank quota
            previous_daily_limit = state.daily_time_bank_minutes
            raw_new_level = mutation.payload.get("new_level")
            raw_drop = mutation.payload.get("level_drop")
            if isinstance(raw_new_level, int):
                state.current_level = clamp_level(min(state.current_level, raw_new_level))
            elif isinstance(raw_drop, int) and raw_drop > 0:
                state.current_level = clamp_level(state.current_level - raw_drop)
            else:
                state.current_level = clamp_level(state.current_level - 1)
            # Invariant: level demotion MUST NEVER increase the user's daily quota
            if previous_daily_limit is not None and state.daily_time_bank_minutes is not None:
                state.daily_time_bank_minutes = min(
                    previous_daily_limit, state.daily_time_bank_minutes
                )

        elif mutation.event_type == "level_progression":
            eval_id = mutation.payload.get("evaluation_id")
            if isinstance(eval_id, str) and eval_id.strip():
                if eval_id in (state.processed_evaluation_ids or []):
                    return True  # Event archived, but weekly evaluation already applied
                state.processed_evaluation_ids = sorted(
                    set(state.processed_evaluation_ids or []).union({eval_id.strip()})
                )
            raw_to_level = mutation.payload.get("to_level")
            if isinstance(raw_to_level, int):
                state.current_level = clamp_level(raw_to_level)
            merged_ranks = merge_unlocked_ranks(
                state.unlocked_ranks or [],
                current_level=state.current_level,
            )
            state.unlocked_ranks = merged_ranks
            state.highest_rank_achieved = highest_rank(merged_ranks, state.current_level)

        elif mutation.event_type == "emergency_unlock":
            # Emergency Unlock is tracked separately from ordinary Time Bank balance
            state.emergency_unlock_count += 1

        return True

    @staticmethod
    def _to_state_response(state: UserSyncState) -> UserSyncStateResponse:
        return UserSyncStateResponse(
            sync_revision=state.sync_revision,
            preferences=state.preferences or {},
            preferences_version=state.preferences_version,
            locker_version=state.locker_version,
            protection_mode=state.protection_mode,
            starting_daily_limit_minutes=state.starting_daily_limit_minutes,
            daily_time_bank_minutes=state.daily_time_bank_minutes,
            time_bank_used_minutes_today=state.time_bank_used_minutes_today,
            time_bank_date_key=state.time_bank_date_key,
            current_level=state.current_level,
            current_rank=rank_for_level(state.current_level).value,
            highest_rank_achieved=state.highest_rank_achieved,
            unlocked_ranks=state.unlocked_ranks or ["BRONZE"],
            next_evaluation_at=state.next_evaluation_at,
            processed_evaluation_ids=state.processed_evaluation_ids or [],
            weekly_compliant_days=state.weekly_compliant_days,
            weekly_evaluated_days=state.weekly_evaluated_days,
            focus_streak_days=state.focus_streak_days,
            emergency_unlock_count=state.emergency_unlock_count,
            blocked_attempt_count=state.blocked_attempt_count,
            updated_at=state.updated_at,
        )
