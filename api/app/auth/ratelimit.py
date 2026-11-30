"""In-memory sliding-window limits for login attempts.

In memory is enough here: the API runs as exactly one process, and a restart
resetting the counters costs an attacker a pod restart they cannot trigger.
"""

import time
from collections import defaultdict, deque


class SlidingWindow:
    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
        return hits

    def retry_after(self, key: str) -> int:
        """Seconds until another attempt is allowed; 0 if allowed now."""
        now = time.monotonic()
        hits = self._prune(key, now)
        if len(hits) < self.limit:
            return 0
        return max(1, int(self.window - (now - hits[0])) + 1)

    def hit(self, key: str) -> None:
        self._hits[key].append(time.monotonic())

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def clear(self) -> None:
        self._hits.clear()


# Failed logins per username: slows guessing one account from many addresses.
failed_by_username = SlidingWindow(limit=5, window_seconds=15 * 60)
# All logins per client address: slows spraying many accounts from one place.
attempts_by_ip = SlidingWindow(limit=20, window_seconds=15 * 60)
