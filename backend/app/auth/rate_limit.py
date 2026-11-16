"""Sliding-window rate limits for login, sign-up and expensive endpoints."""
import math
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException, Request, status

from app.auth.security import get_current_user
from app.db.models import User

# Expensive work per user (uploads, parses, rule runs, exports), shared across those endpoints.
HEAVY_LIMIT = 60
HEAVY_WINDOW_SECONDS = 60

# Failed password sign-ins per (client IP, email) before that pair is locked out, so an attacker
# elsewhere cannot lock the owner out. Unknown emails are counted too, so a lockout does not
# reveal which accounts exist.
LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60
# Backstop per email across all IPs against distributed credential stuffing.
LOGIN_EMAIL_MAX_FAILURES = 50

_SWEEP_THRESHOLD = 10_000


class RateLimiter:
    """In-process counters keyed by caller.

    shortcut: counters live in process memory, so each uvicorn worker or replica counts
    separately and a restart resets them; move to Redis before running more than one worker.
    """

    def __init__(self) -> None:
        self._hits: dict[str, tuple[float, deque[float]]] = {}
        self._lock = threading.Lock()
        self._last_sweep = 0.0

    def hit(
        self,
        key: str,
        limit: int,
        window_seconds: float,
        *,
        record: bool = True,
        detail: str = "Too many requests. Please try again later.",
    ) -> None:
        """Raise 429 once ``limit`` hits sit inside the window; otherwise count this one unless ``record`` is False."""
        now = time.monotonic()
        with self._lock:
            hits = self._live_hits(key, window_seconds, now)
            if len(hits) >= limit:
                retry_after = max(1, math.ceil(hits[0] + window_seconds - now))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=detail,
                    headers={"Retry-After": str(retry_after)},
                )
            if record:
                hits.append(now)

    def record(self, key: str, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._live_hits(key, window_seconds, now).append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def _live_hits(self, key: str, window_seconds: float, now: float) -> deque[float]:
        if len(self._hits) >= _SWEEP_THRESHOLD and now - self._last_sweep > 1:
            self._sweep(now)
        _, hits = self._hits.setdefault(key, (window_seconds, deque()))
        while hits and hits[0] <= now - window_seconds:
            hits.popleft()
        return hits

    def _sweep(self, now: float) -> None:
        self._last_sweep = now
        for key, (window, hits) in list(self._hits.items()):
            if not hits or hits[-1] <= now - window:
                del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    # Behind a reverse proxy, run uvicorn with --proxy-headers --forwarded-allow-ips=<proxy ip>
    # so request.client is the real caller instead of the proxy.
    return request.client.host if request.client else "unknown"


def limit_heavy(current_user: User = Depends(get_current_user)) -> None:
    limiter.hit(f"heavy:user:{current_user.id}", HEAVY_LIMIT, HEAVY_WINDOW_SECONDS)
