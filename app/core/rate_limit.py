"""Lightweight in-memory sliding-window rate limiter for AI-backed endpoints."""

from __future__ import annotations

import asyncio
import math
import time
from collections import defaultdict, deque

from app.core.exceptions import RateLimitExceededError


class SlidingWindowRateLimiter:
    """Per-key sliding window rate limiter safe for async single-process VPS deployments."""

    def __init__(self, *, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check_and_record(self, key: str) -> None:
        """Raise RateLimitExceededError if key exceeds allowed quota in window."""
        now = time.monotonic()
        cutoff = now - self._window_seconds

        async with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_requests:
                retry_after = max(1, math.ceil(self._window_seconds - (now - bucket[0])))
                raise RateLimitExceededError(retry_after_seconds=retry_after)

            bucket.append(now)

    async def reset(self) -> None:
        """Clear all tracked windows (useful in tests)."""
        async with self._lock:
            self._hits.clear()

