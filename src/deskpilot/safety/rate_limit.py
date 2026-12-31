"""Token-bucket rate limiting and runaway circuit-breaker stop for DeskPilot."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Callable

from deskpilot.safety.base import (
    ActionRequest,
    PermissionEffect,
    PolicyDecision,
    RiskLevel,
    SafetyGuard,
)


class CircuitState(str, Enum):
    """Operational states of a runaway-protection circuit breaker."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True, slots=True)
class RateLimitConfig:
    """Parameters governing per-key token bucket refill and circuit breaker thresholds."""

    capacity: float = 20.0
    refill_per_second: float = 5.0
    failure_threshold: int = 5
    reset_timeout_seconds: float = 30.0
    max_consecutive_denials: int = 10


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Decision returned when attempting to consume tokens from a ``TokenBucket``."""

    allowed: bool
    remaining_tokens: float
    retry_after_seconds: float = 0.0


class TokenBucket:
    """Thread-safe token bucket allowing controlled bursts up to ``capacity``."""

    def __init__(
        self,
        capacity: float,
        refill_per_second: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("capacity and refill_per_second must be positive")
        self._capacity = float(capacity)
        self._refill = float(refill_per_second)
        self._clock = clock
        self._tokens = float(capacity)
        self._last_refill = clock()
        self._lock = threading.Lock()

    def consume(self, tokens: float = 1.0) -> RateLimitResult:
        """Attempt to consume ``tokens``, returning whether execution may proceed."""
        with self._lock:
            now = self._clock()
            elapsed = max(0.0, now - self._last_refill)
            self._tokens = min(self._capacity, self._tokens + elapsed * self._refill)
            self._last_refill = now
            if self._tokens >= tokens:
                self._tokens -= tokens
                return RateLimitResult(allowed=True, remaining_tokens=self._tokens)
            deficit = tokens - self._tokens
            wait_time = deficit / self._refill
            return RateLimitResult(
                allowed=False,
                remaining_tokens=self._tokens,
                retry_after_seconds=wait_time,
            )


class CircuitBreaker:
    """Halts repeated failing or runaway actions after hitting a failure threshold."""

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_timeout_seconds: float = 30.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._reset_timeout = reset_timeout_seconds
        self._clock = clock
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    @property
    def state(self) -> CircuitState:
        """Return current circuit state, transitioning OPEN -> HALF_OPEN when cooled down."""
        with self._lock:
            if (
                self._state == CircuitState.OPEN
                and self._opened_at is not None
                and (self._clock() - self._opened_at) >= self._reset_timeout
            ):
                self._state = CircuitState.HALF_OPEN
            return self._state

    def allow_request(self) -> bool:
        """Return True when the circuit permits an action attempt."""
        return self.state != CircuitState.OPEN

    def record_success(self) -> None:
        """Record a successful action, closing the circuit and resetting counters."""
        with self._lock:
            self._failures = 0
            self._opened_at = None
            self._state = CircuitState.CLOSED

    def record_failure(self) -> CircuitState:
        """Record a failure and trip the circuit OPEN if the threshold is reached."""
        with self._lock:
            self._failures += 1
            if self._state == CircuitState.HALF_OPEN or self._failures >= self._threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
            return self._state

    def trip(self) -> None:
        """Manually force the circuit breaker OPEN (emergency stop)."""
        with self._lock:
            self._state = CircuitState.OPEN
            self._opened_at = self._clock()


class RateLimiter(SafetyGuard):
    """Combines per-actor/action token buckets with a global runaway circuit breaker."""

    def __init__(
        self,
        config: RateLimitConfig | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config or RateLimitConfig()
        self._clock = clock
        self._buckets: dict[str, TokenBucket] = {}
        self._breaker = CircuitBreaker(
            failure_threshold=self._config.failure_threshold,
            reset_timeout_seconds=self._config.reset_timeout_seconds,
            clock=clock,
        )
        self._consecutive_denials = 0
        self._lock = threading.Lock()

    @property
    def breaker(self) -> CircuitBreaker:
        """Expose the backing runaway circuit breaker."""
        return self._breaker

    def emergency_stop(self) -> None:
        """Immediately open the circuit breaker to halt all further actions."""
        self._breaker.trip()

    def check_key(self, key: str, *, tokens: float = 1.0) -> RateLimitResult:
        """Consume tokens for ``key`` and update runaway denial counters."""
        if not self._breaker.allow_request():
            return RateLimitResult(
                allowed=False,
                remaining_tokens=0.0,
                retry_after_seconds=self._config.reset_timeout_seconds,
            )
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = TokenBucket(
                    self._config.capacity,
                    self._config.refill_per_second,
                    clock=self._clock,
                )
                self._buckets[key] = bucket

        result = bucket.consume(tokens)
        with self._lock:
            if result.allowed:
                self._consecutive_denials = 0
            else:
                self._consecutive_denials += 1
                if self._consecutive_denials >= self._config.max_consecutive_denials:
                    self._breaker.trip()
        return result

    def check(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate ``request`` against both the circuit breaker and actor rate bucket."""
        key = f"{request.actor}:{request.category.value}"
        if not self._breaker.allow_request():
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason="Runaway circuit breaker is OPEN; actions halted",
                risk_level=RiskLevel.CRITICAL,
            )
        result = self.check_key(key)
        if not result.allowed:
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason=f"Rate limit exceeded for '{key}'; retry after {result.retry_after_seconds:.2f}s",
                risk_level=RiskLevel.MEDIUM,
            )
        return PolicyDecision(
            effect=PermissionEffect.ALLOW,
            reason=f"Within rate limit ({result.remaining_tokens:.1f} tokens remaining)",
            risk_level=RiskLevel.LOW,
        )
