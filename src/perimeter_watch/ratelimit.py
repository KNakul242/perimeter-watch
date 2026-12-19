"""Rate limits for live questions on the public demo (D23): per viewer and a global daily cap.

In-process memory: it resets when the app restarts, which only ever loosens the limit. The
client IP can be spoofed (Streamlit's docs say so), which is why the global cap exists.
"""

import threading
from collections import deque


class RateLimiter:
    def __init__(self, per_key: int = 5, window_s: int = 600, daily: int = 90):
        """per_key/window_s: live questions per viewer. daily: requests per day to the budgeted
        provider (Cerebras, D70); it doesn't block questions, it decides whether that
        provider is tried (the chain falls through to Groq once it's spent)."""
        self.per_key, self.window_s, self.daily = per_key, window_s, daily
        self.hits: dict[str, deque] = {}
        self.day: int | None = None
        self.day_count = 0
        self.lock = threading.Lock()

    def allow(self, key: str, now: float) -> tuple[bool, str]:
        with self.lock:
            q = self.hits.setdefault(key, deque())
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if len(q) >= self.per_key:
                wait = int((self.window_s - (now - q[0])) // 60) + 1
                return False, f"Too many questions; try again in about {wait} minutes."
            q.append(now)
            return True, ""

    def _roll(self, now: float) -> None:
        day = int(now // 86_400)
        if day != self.day:
            self.day, self.day_count = day, 0

    def remaining(self, now: float) -> int:
        """Requests left today in the budgeted provider's allowance (D70)."""
        with self.lock:
            self._roll(now)
            return max(0, self.daily - self.day_count)

    def charge(self, requests: int, now: float) -> None:
        """Record the provider requests a live question actually made."""
        with self.lock:
            self._roll(now)
            self.day_count += requests
