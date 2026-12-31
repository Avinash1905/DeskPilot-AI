"""Middleware helpers for DeskPilot-AI API.

Includes pure-Python request context tracking, security headers, and a
thread-safe token-bucket rate limiter. FastAPI/Starlette middleware wiring
is enabled only when ``fastapi`` is installed.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

try:
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    HAS_STARLETTE = True
except ImportError:  # pragma: no cover - optional dependency
    BaseHTTPMiddleware = object  # type: ignore[assignment,misc]
    JSONResponse = None  # type: ignore[assignment,misc]
    HAS_STARLETTE = False

try:
    from fastapi.middleware.cors import CORSMiddleware

    HAS_FASTAPI_CORS = True
except ImportError:  # pragma: no cover - optional dependency
    CORSMiddleware = None  # type: ignore[assignment,misc]
    HAS_FASTAPI_CORS = False

logger = logging.getLogger("deskpilot.api.middleware")

REQUEST_ID_HEADER = "X-Request-ID"
PROCESS_TIME_HEADER = "X-Process-Time-Ms"


def generate_request_id() -> str:
    """Return a short, URL-safe correlation identifier."""
    return uuid.uuid4().hex


def build_security_headers() -> dict[str, str]:
    """Return baseline security headers applied to every HTTP response."""
    return {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }


@dataclass(frozen=True)
class RequestContext:
    """Lightweight metadata captured for an inbound API request."""

    request_id: str
    method: str
    path: str
    client_ip: str = "127.0.0.1"
    started_at: float = field(default_factory=time.monotonic)

    def elapsed_ms(self) -> float:
        return round((time.monotonic() - self.started_at) * 1000.0, 2)


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of checking a rate-limit bucket."""

    allowed: bool
    remaining: int
    retry_after_seconds: float


class TokenBucketLimiter:
    """Thread-safe per-key token bucket rate limiter."""

    def __init__(
        self,
        capacity: int = 60,
        refill_per_second: float = 1.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if refill_per_second <= 0:
            raise ValueError("refill_per_second must be positive")
        self.capacity = capacity
        self.refill_per_second = refill_per_second
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def check(self, key: str, cost: float = 1.0) -> RateLimitResult:
        """Consume ``cost`` tokens for ``key`` if available."""
        if cost <= 0:
            raise ValueError("cost must be positive")
        now = self._clock()
        with self._lock:
            tokens, last_ts = self._buckets.get(key, (float(self.capacity), now))
            elapsed = max(0.0, now - last_ts)
            tokens = min(float(self.capacity), tokens + elapsed * self.refill_per_second)
            if tokens >= cost:
                tokens -= cost
                self._buckets[key] = (tokens, now)
                return RateLimitResult(
                    allowed=True,
                    remaining=int(tokens),
                    retry_after_seconds=0.0,
                )
            deficit = cost - tokens
            retry_after = deficit / self.refill_per_second
            self._buckets[key] = (tokens, now)
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(retry_after, 3),
            )

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(key, None)


if HAS_STARLETTE:

    class RequestContextMiddleware(BaseHTTPMiddleware):
        """Attach correlation ID, timing, security headers, and rate limiting."""

        def __init__(self, app: Any, limiter: TokenBucketLimiter | None = None) -> None:
            super().__init__(app)
            self.limiter = limiter

        async def dispatch(self, request: Any, call_next: Callable[[Any], Any]) -> Any:
            request_id = request.headers.get(REQUEST_ID_HEADER) or generate_request_id()
            client_host = request.client.host if request.client else "127.0.0.1"
            ctx = RequestContext(
                request_id=request_id,
                method=request.method,
                path=request.url.path,
                client_ip=client_host,
            )

            if self.limiter is not None and ctx.path not in {"/health", "/ready"}:
                limit = self.limiter.check(client_host)
                if not limit.allowed:
                    headers = {
                        REQUEST_ID_HEADER: ctx.request_id,
                        "Retry-After": str(limit.retry_after_seconds),
                        **build_security_headers(),
                    }
                    return JSONResponse(
                        status_code=429,
                        content={
                            "error": "rate_limit_exceeded",
                            "message": "Too many requests; retry later.",
                            "request_id": ctx.request_id,
                            "retry_after_seconds": limit.retry_after_seconds,
                        },
                        headers=headers,
                    )

            request.state.context = ctx
            response = await call_next(request)
            elapsed = ctx.elapsed_ms()
            response.headers[REQUEST_ID_HEADER] = ctx.request_id
            response.headers[PROCESS_TIME_HEADER] = f"{elapsed:.2f}"
            for header, value in build_security_headers().items():
                response.headers.setdefault(header, value)
            logger.info(
                "api_request method=%s path=%s status=%s elapsed_ms=%.2f request_id=%s",
                ctx.method,
                ctx.path,
                getattr(response, "status_code", 0),
                elapsed,
                ctx.request_id,
            )
            return response

else:  # pragma: no cover - optional dependency

    class RequestContextMiddleware:  # type: ignore[no-redef]
        """Placeholder when Starlette is not installed."""

        def __init__(self, app: Any, limiter: TokenBucketLimiter | None = None) -> None:
            self.app = app
            self.limiter = limiter


def register_middleware(
    app: Any,
    *,
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173"),
    rate_limit_capacity: int = 120,
    rate_limit_refill: float = 2.0,
) -> TokenBucketLimiter:
    """Attach CORS and context/rate-limit middleware to a FastAPI app."""
    limiter = TokenBucketLimiter(
        capacity=rate_limit_capacity,
        refill_per_second=rate_limit_refill,
    )
    if HAS_STARLETTE:
        app.add_middleware(RequestContextMiddleware, limiter=limiter)
    if HAS_FASTAPI_CORS and cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    return limiter
