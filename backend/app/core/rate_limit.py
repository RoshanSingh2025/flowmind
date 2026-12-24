"""In-memory sliding-window rate limiter for auth and upload endpoints."""

from __future__ import annotations

import time
from collections import OrderedDict, deque

from fastapi import Request

from app.core.config import Settings
from app.core.exceptions import RateLimitError


class InMemoryRateLimiter:
    """Bounded single-process sliding-window counter per `(scope, client_ip)`.

    Periodically prunes stale buckets and evicts least-recently-used keys when
    `max_keys` is reached so spoofed or rotating client IPs cannot exhaust RAM.
    """

    def __init__(self, *, max_keys: int = 10_000) -> None:
        self._max_keys = max(1, max_keys)
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._window_by_key: dict[str, int] = {}

    def _prune(self, now: float) -> None:
        expired_keys = [
            key
            for key, bucket in self._buckets.items()
            if not bucket or bucket[-1] <= (now - self._window_by_key.get(key, 60))
        ]
        for key in expired_keys:
            self._buckets.pop(key, None)
            self._window_by_key.pop(key, None)

        while len(self._buckets) >= self._max_keys:
            oldest_key, _ = self._buckets.popitem(last=False)
            self._window_by_key.pop(oldest_key, None)

    def check(self, *, key: str, max_requests: int, window_seconds: int) -> None:
        """Record a hit for `key` and raise `RateLimitError` if threshold exceeded."""
        if max_requests <= 0 or window_seconds <= 0:
            return

        now = time.monotonic()
        if key not in self._buckets and len(self._buckets) >= self._max_keys:
            self._prune(now)

        cutoff = now - window_seconds
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._buckets[key] = bucket
        else:
            self._buckets.move_to_end(key)
        self._window_by_key[key] = window_seconds

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= max_requests:
            raise RateLimitError(
                f"Rate limit exceeded. Maximum {max_requests} requests per {window_seconds}s."
            )

        bucket.append(now)


def _client_key(request: Request, scope: str, *, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip()
            if client_ip:
                return f"{scope}:{client_ip}"
    client_ip = request.client.host if request.client and request.client.host else "unknown"
    return f"{scope}:{client_ip}"


def enforce_rate_limit(
    *,
    request: Request,
    settings: Settings,
    scope: str,
    max_requests: int,
    window_seconds: int,
) -> None:
    """Check `app.state.rate_limiter` if enabled in `settings`."""
    if not settings.rate_limit_enabled:
        return

    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return

    limiter.check(
        key=_client_key(
            request,
            scope,
            trust_proxy_headers=bool(getattr(settings, "trust_proxy_headers", False)),
        ),
        max_requests=max_requests,
        window_seconds=window_seconds,
    )
