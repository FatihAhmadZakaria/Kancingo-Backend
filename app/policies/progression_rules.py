"""Kancingo domain business rules for global progression, ranks, protection modes, and Time Bank."""

from __future__ import annotations

from enum import Enum

GLOBAL_MIN_LEVEL = 1
GLOBAL_MAX_LEVEL = 10
MIN_DAILY_TIME_BANK_MINUTES = 15

# WhatsApp must never be included in automatic social media recommendations
EXCLUDED_FROM_SOCIAL_RECOMMENDATIONS = frozenset(
    {
        "com.whatsapp",
        "com.whatsapp.w4b",
    }
)


class CapyRank(str, Enum):
    """Global rank tiers mapped deterministically to Levels 1-10."""

    BRONZE = "BRONZE"
    SILVER = "SILVER"
    GOLD = "GOLD"
    PLATINUM = "PLATINUM"
    DIAMOND = "DIAMOND"


RANK_ORDER: dict[CapyRank, int] = {
    CapyRank.BRONZE: 0,
    CapyRank.SILVER: 1,
    CapyRank.GOLD: 2,
    CapyRank.PLATINUM: 3,
    CapyRank.DIAMOND: 4,
}


class ProtectionMode(str, Enum):
    """Supported App Locker protection modes (consistent with Android contracts)."""

    LIGHT = "light"
    MEDIUM = "medium"
    HIGH = "high"
    CUSTOM = "custom"
    BEHAVIORAL_INSIGHT = "behavioral_insight"


_PROTECTION_MODE_ALIASES: dict[str, ProtectionMode] = {
    "light": ProtectionMode.LIGHT,
    "medium": ProtectionMode.MEDIUM,
    "balanced": ProtectionMode.MEDIUM,
    "high": ProtectionMode.HIGH,
    "intensive": ProtectionMode.HIGH,
    "strict": ProtectionMode.HIGH,
    "custom": ProtectionMode.CUSTOM,
    "behavioral_insight": ProtectionMode.BEHAVIORAL_INSIGHT,
}


def normalize_protection_mode(raw: str | None) -> ProtectionMode:
    """Normalize Android/backend mode aliases cleanly without resetting progression."""
    if not raw or not raw.strip():
        return ProtectionMode.MEDIUM
    key = raw.strip().lower()
    mode = _PROTECTION_MODE_ALIASES.get(key)
    if mode is None:
        raise ValueError(
            f"Unsupported protection_mode '{raw}'. "
            "Allowed values: light, medium (balanced), high (intensive), custom, behavioral_insight."
        )
    return mode


def clamp_level(level: int) -> int:
    """Clamp global behavioral progression level strictly to 1..10."""
    return max(GLOBAL_MIN_LEVEL, min(GLOBAL_MAX_LEVEL, int(level)))


def rank_for_level(level: int) -> CapyRank:
    """Map global level (1-10) to canonical rank category:

    - Bronze: Levels 1-2
    - Silver: Levels 3-4
    - Gold: Levels 5-6
    - Platinum: Levels 7-8
    - Diamond: Levels 9-10
    """
    lvl = clamp_level(level)
    if lvl <= 2:
        return CapyRank.BRONZE
    if lvl <= 4:
        return CapyRank.SILVER
    if lvl <= 6:
        return CapyRank.GOLD
    if lvl <= 8:
        return CapyRank.PLATINUM
    return CapyRank.DIAMOND


def merge_unlocked_ranks(*rank_collections: list[str] | set[str], current_level: int) -> list[str]:
    """Return deterministically sorted union of unlocked ranks (always includes BRONZE + current)."""
    parsed: set[CapyRank] = {CapyRank.BRONZE, rank_for_level(current_level)}
    for coll in rank_collections:
        for item in coll:
            try:
                parsed.add(CapyRank(str(item).strip().upper()))
            except ValueError:
                continue
    return [rank.value for rank in sorted(parsed, key=lambda r: RANK_ORDER[r])]


def highest_rank(unlocked_ranks: list[str], current_level: int) -> str:
    """Determine highest permanently unlocked rank."""
    merged = merge_unlocked_ranks(unlocked_ranks, current_level=current_level)
    return merged[-1]


def enforce_time_bank_stacking_cap(
    *,
    daily_allocation_minutes: int | None,
    carried_over_minutes: int = 0,
) -> int | None:
    """Enforce global Time Bank single-allocation stacking limit.

    Unused time must never accumulate indefinitely; effective balance cannot exceed
    one daily allocation on top of the current day (or maximum 1x daily allocation cap
    when stacking carryover is tracked).
    """
    if daily_allocation_minutes is None:
        return None
    base = max(MIN_DAILY_TIME_BANK_MINUTES, daily_allocation_minutes)
    safe_carry = max(0, min(carried_over_minutes, base))
    return base + safe_carry
