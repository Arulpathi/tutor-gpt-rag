"""Bounded process-local sliding-window rate limiter."""

import threading
import time
from collections import deque


class SlidingWindowRateLimiter:
    """Thread-safe process-local sliding-window rate limiter with bounded bucket storage."""

    def __init__(self, *, max_keys: int = 10_000) -> None:
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    @property
    def tracked_key_count(self) -> int:
        """Return number of currently tracked rate-limit buckets."""
        with self._lock:
            return len(self._buckets)

    def check_and_record(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Check whether key is within limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                self._evict_stale(cutoff)

            bucket = self._buckets.setdefault(key, deque(maxlen=limit))
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0

    def _evict_stale(self, cutoff: float) -> None:
        stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
        for k in stale_keys:
            del self._buckets[k]
        while len(self._buckets) >= self._max_keys:
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]
