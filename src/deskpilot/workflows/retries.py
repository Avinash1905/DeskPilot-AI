"""Retry policies, backoff calculation, and fallback handler chains for workflows."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import random
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class BackoffStrategy(str, Enum):
    """Delay growth curves applied between retry attempts."""

    FIXED = "fixed"
    LINEAR = "linear"
    EXPONENTIAL = "exponential"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Configuration governing retry attempts and delay computation."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.25
    max_delay_seconds: float = 30.0
    backoff: BackoffStrategy = BackoffStrategy.EXPONENTIAL
    jitter_ratio: float = 0.0
    retryable_exceptions: tuple[type[BaseException], ...] = (Exception,)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if not 0.0 <= self.jitter_ratio <= 1.0:
            raise ValueError("jitter_ratio must be in [0.0, 1.0]")

    def compute_delay(self, attempt_number: int, *, rng: random.Random | None = None) -> float:
        """Compute delay in seconds after ``attempt_number`` (1-indexed) fails."""
        if self.backoff == BackoffStrategy.FIXED:
            delay = self.base_delay_seconds
        elif self.backoff == BackoffStrategy.LINEAR:
            delay = self.base_delay_seconds * attempt_number
        else:
            delay = self.base_delay_seconds * (2 ** (attempt_number - 1))

        delay = min(delay, self.max_delay_seconds)
        if self.jitter_ratio > 0.0:
            generator = rng or random.Random()
            spread = delay * self.jitter_ratio
            delay = max(0.0, delay + generator.uniform(-spread, spread))
        return delay

    def should_retry(self, attempt_number: int, exc: BaseException) -> bool:
        """Return True if another retry attempt should occur after ``exc``."""
        return attempt_number < self.max_attempts and isinstance(exc, self.retryable_exceptions)


@dataclass(frozen=True, slots=True)
class RetryAttempt:
    """Audit record for a single execution attempt inside ``RetryExecutor``."""

    attempt: int
    succeeded: bool
    error: str | None = None
    delay_seconds: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class RetryOutcome:
    """Aggregate result returned by ``RetryExecutor.execute``."""

    succeeded: bool
    value: Any = None
    error: BaseException | None = None
    used_fallback: bool = False
    attempts: list[RetryAttempt] = field(default_factory=list)

    @property
    def attempt_count(self) -> int:
        """Return total number of primary attempts executed."""
        return len(self.attempts)


class RetryExecutor:
    """Runs callables under a ``RetryPolicy`` with injectable sleep for testing."""

    def __init__(
        self,
        policy: RetryPolicy | None = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._policy = policy or RetryPolicy()
        self._sleep = sleep_fn
        self._rng = rng

    @property
    def policy(self) -> RetryPolicy:
        """Return the active retry policy."""
        return self._policy

    def execute(
        self,
        func: Callable[[], T],
        *,
        fallback: Callable[[BaseException], T] | None = None,
    ) -> RetryOutcome:
        """Execute ``func`` honoring retries and invoking ``fallback`` if exhausted."""
        attempts: list[RetryAttempt] = []
        last_exc: BaseException | None = None

        for attempt in range(1, self._policy.max_attempts + 1):
            try:
                value = func()
                attempts.append(RetryAttempt(attempt=attempt, succeeded=True))
                return RetryOutcome(succeeded=True, value=value, attempts=attempts)
            except Exception as exc:
                last_exc = exc
                will_retry = self._policy.should_retry(attempt, exc)
                delay = self._policy.compute_delay(attempt, rng=self._rng) if will_retry else 0.0
                attempts.append(
                    RetryAttempt(
                        attempt=attempt,
                        succeeded=False,
                        error=f"{type(exc).__name__}: {exc}",
                        delay_seconds=delay,
                    )
                )
                if not will_retry:
                    break
                if delay > 0.0:
                    self._sleep(delay)

        assert last_exc is not None
        if fallback is not None:
            try:
                fb_value = fallback(last_exc)
                return RetryOutcome(
                    succeeded=True,
                    value=fb_value,
                    error=last_exc,
                    used_fallback=True,
                    attempts=attempts,
                )
            except Exception as fb_exc:
                return RetryOutcome(succeeded=False, error=fb_exc, attempts=attempts)

        return RetryOutcome(succeeded=False, error=last_exc, attempts=attempts)


class FallbackChain:
    """Sequential chain of fallback handlers evaluated until one succeeds."""

    def __init__(self, handlers: list[tuple[str, Callable[[BaseException], Any]]] | None = None) -> None:
        self._handlers: list[tuple[str, Callable[[BaseException], Any]]] = list(handlers or [])

    def add(self, name: str, handler: Callable[[BaseException], Any]) -> FallbackChain:
        """Append a named fallback handler to the chain."""
        self._handlers.append((name, handler))
        return self

    def invoke(self, error: BaseException) -> tuple[str, Any]:
        """Run handlers in order and return ``(handler_name, result)`` for the first success."""
        last_exc: BaseException = error
        for name, handler in self._handlers:
            try:
                return name, handler(last_exc)
            except Exception as exc:
                last_exc = exc
        raise last_exc
