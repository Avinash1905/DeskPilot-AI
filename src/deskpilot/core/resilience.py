"""Retry policies, exponential backoff, and circuit breaker primitives."""

from __future__ import annotations

import functools
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import ParamSpec, TypeVar

from deskpilot.core.exceptions import CircuitBreakerOpenError, is_retryable_error

P = ParamSpec("P")
R = TypeVar("R")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Configuration controlling retry attempts and backoff timing."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.2
    max_delay_seconds: float = 10.0
    backoff_factor: float = 2.0
    jitter: float = 0.1
    retry_if: Callable[[BaseException], bool] = is_retryable_error

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be >= base_delay_seconds")
        if self.backoff_factor < 1.0:
            raise ValueError("backoff_factor must be >= 1.0")
        if not 0.0 <= self.jitter <= 1.0:
            raise ValueError("jitter must be within [0.0, 1.0]")

    def compute_delay(self, attempt: int, rng: random.Random | None = None) -> float:
        """Compute delay in seconds after a failed 1-indexed attempt."""
        exponent = max(0, attempt - 1)
        raw = min(self.max_delay_seconds, self.base_delay_seconds * (self.backoff_factor**exponent))
        if self.jitter <= 0.0 or raw == 0.0:
            return raw
        generator = rng if rng is not None else random
        offset = (generator.random() * 2.0 - 1.0) * self.jitter * raw
        return max(0.0, min(self.max_delay_seconds, raw + offset))


def execute_with_retry(
    func: Callable[[], R],
    policy: RetryPolicy | None = None,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> R:
    """Execute a zero-arg callable with retries according to a RetryPolicy."""
    active_policy = policy or RetryPolicy()
    last_error: BaseException | None = None
    for attempt in range(1, active_policy.max_attempts + 1):
        try:
            return func()
        except BaseException as exc:
            last_error = exc
            if attempt >= active_policy.max_attempts or not active_policy.retry_if(exc):
                raise
            delay = active_policy.compute_delay(attempt)
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            if delay > 0.0:
                sleep_fn(delay)
    assert last_error is not None  # pragma: no cover
    raise last_error


def retry(
    policy: RetryPolicy | None = None,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator wrapping a callable with retry and exponential backoff."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return execute_with_retry(lambda: func(*args, **kwargs), policy, sleep_fn=sleep_fn)

        return wrapper

    return decorator


class CircuitState(str, Enum):
    """States of a three-state circuit breaker."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True, slots=True)
class CircuitSnapshot:
    """Read-only diagnostic snapshot of a circuit breaker."""

    name: str
    state: CircuitState
    failure_count: int
    success_count: int
    total_rejected: int


class CircuitBreaker:
    """Thread-safe circuit breaker protecting flaky local or external operations."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout_seconds: float = 30.0,
        half_open_success_threshold: int = 2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout_seconds < 0:
            raise ValueError("recovery_timeout_seconds must be >= 0")
        if half_open_success_threshold < 1:
            raise ValueError("half_open_success_threshold must be >= 1")

        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout_seconds = recovery_timeout_seconds
        self.half_open_success_threshold = half_open_success_threshold
        self._clock = clock
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._success_count = 0
        self._opened_at: float | None = None
        self._total_rejected = 0

    def _transition_if_ready(self) -> None:
        if self._state == CircuitState.OPEN and self._opened_at is not None:
            elapsed = self._clock() - self._opened_at
            if elapsed >= self.recovery_timeout_seconds:
                self._state = CircuitState.HALF_OPEN
                self._success_count = 0

    @property
    def state(self) -> CircuitState:
        """Return the current effective state of the circuit breaker."""
        with self._lock:
            self._transition_if_ready()
            return self._state

    def before_call(self) -> None:
        """Check whether an invocation may proceed, or raise CircuitBreakerOpenError."""
        with self._lock:
            self._transition_if_ready()
            if self._state == CircuitState.OPEN:
                self._total_rejected += 1
                raise CircuitBreakerOpenError(
                    f"Circuit breaker '{self.name}' is OPEN",
                    context={"breaker": self.name, "failure_count": self._failure_count},
                )

    def record_success(self) -> None:
        """Record a successful invocation and close the breaker if recovered."""
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._success_count += 1
                if self._success_count >= self.half_open_success_threshold:
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    self._success_count = 0
                    self._opened_at = None
            elif self._state == CircuitState.CLOSED:
                self._failure_count = 0

    def record_failure(self) -> None:
        """Record a failed invocation and open the breaker when threshold is reached."""
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._success_count = 0
                return
            self._failure_count += 1
            if self._failure_count >= self.failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()

    def call(self, func: Callable[[], R]) -> R:
        """Execute a zero-arg callable guarded by this circuit breaker."""
        self.before_call()
        try:
            result = func()
        except BaseException:
            self.record_failure()
            raise
        self.record_success()
        return result

    def reset(self) -> None:
        """Force the circuit breaker back to CLOSED."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._success_count = 0
            self._opened_at = None

    def snapshot(self) -> CircuitSnapshot:
        """Return a diagnostic snapshot of breaker counters and state."""
        with self._lock:
            self._transition_if_ready()
            return CircuitSnapshot(
                name=self.name,
                state=self._state,
                failure_count=self._failure_count,
                success_count=self._success_count,
                total_rejected=self._total_rejected,
            )
