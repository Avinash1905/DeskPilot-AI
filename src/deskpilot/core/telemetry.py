"""In-memory telemetry metrics and lightweight tracing spans."""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

_active_span_var: ContextVar[Span | None] = ContextVar("deskpilot_active_span", default=None)

Labels = tuple[tuple[str, str], ...]


def _normalize_labels(labels: Mapping[str, Any] | None) -> Labels:
    if not labels:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


@dataclass(slots=True)
class HistogramSummary:
    """Aggregated summary statistics for a histogram metric."""

    count: int
    total: float
    minimum: float
    maximum: float
    mean: float
    p50: float
    p95: float
    p99: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "total": round(self.total, 6),
            "min": round(self.minimum, 6),
            "max": round(self.maximum, 6),
            "mean": round(self.mean, 6),
            "p50": round(self.p50, 6),
            "p95": round(self.p95, 6),
            "p99": round(self.p99, 6),
        }


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


@dataclass(slots=True)
class Span:
    """Represents a single timed tracing span."""

    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    status: str = "ok"
    error: str | None = None
    start_time_ns: int = field(default_factory=time.time_ns)
    start_perf_ns: int = field(default_factory=time.perf_counter_ns)
    end_perf_ns: int | None = None

    def set_attribute(self, key: str, value: Any) -> None:
        """Attach an attribute to the span."""
        self.attributes[key] = value

    def add_event(self, name: str, **attributes: Any) -> None:
        """Record a timestamped event inside this span."""
        self.events.append({
            "name": name,
            "timestamp_ns": time.time_ns(),
            "attributes": dict(attributes),
        })

    def record_exception(self, exc: BaseException) -> None:
        """Mark the span as failed with exception details."""
        self.status = "error"
        self.error = f"{type(exc).__name__}: {exc}"
        self.add_event("exception", type=type(exc).__name__, message=str(exc))

    def end(self) -> None:
        """Close the span if not already ended."""
        if self.end_perf_ns is None:
            self.end_perf_ns = time.perf_counter_ns()

    @property
    def duration_ms(self) -> float | None:
        """Return span duration in milliseconds, or None if still open."""
        if self.end_perf_ns is None:
            return None
        return (self.end_perf_ns - self.start_perf_ns) / 1_000_000.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize span data for inspection or export."""
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "status": self.status,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "attributes": dict(self.attributes),
            "events": list(self.events),
        }


class TelemetryRegistry:
    """Thread-safe collector for metrics and bounded tracing spans."""

    def __init__(self, *, enabled: bool = True, max_spans: int = 2000, max_samples: int = 1000) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, Labels], float] = {}
        self._gauges: dict[tuple[str, Labels], float] = {}
        self._histograms: dict[tuple[str, Labels], deque[float]] = {}
        self._spans: deque[Span] = deque(maxlen=max_spans)
        self._max_samples = max_samples

    def increment(self, name: str, amount: float = 1.0, labels: Mapping[str, Any] | None = None) -> None:
        """Increment a counter metric."""
        if not self.enabled:
            return
        key = (name, _normalize_labels(labels))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + amount

    def set_gauge(self, name: str, value: float, labels: Mapping[str, Any] | None = None) -> None:
        """Set a gauge metric to a specific value."""
        if not self.enabled:
            return
        key = (name, _normalize_labels(labels))
        with self._lock:
            self._gauges[key] = value

    def observe(self, name: str, value: float, labels: Mapping[str, Any] | None = None) -> None:
        """Record an observation in a histogram metric."""
        if not self.enabled:
            return
        key = (name, _normalize_labels(labels))
        with self._lock:
            bucket = self._histograms.get(key)
            if bucket is None:
                bucket = deque(maxlen=self._max_samples)
                self._histograms[key] = bucket
            bucket.append(value)

    def get_counter(self, name: str, labels: Mapping[str, Any] | None = None) -> float:
        """Return the current value of a counter metric."""
        key = (name, _normalize_labels(labels))
        with self._lock:
            return self._counters.get(key, 0.0)

    def get_gauge(self, name: str, labels: Mapping[str, Any] | None = None) -> float | None:
        """Return the current value of a gauge metric, if present."""
        key = (name, _normalize_labels(labels))
        with self._lock:
            return self._gauges.get(key)

    def summarize_histogram(self, name: str, labels: Mapping[str, Any] | None = None) -> HistogramSummary | None:
        """Compute percentile summary statistics for a histogram metric."""
        key = (name, _normalize_labels(labels))
        with self._lock:
            bucket = self._histograms.get(key)
            if not bucket:
                return None
            values = sorted(bucket)
        total = sum(values)
        return HistogramSummary(
            count=len(values),
            total=total,
            minimum=values[0],
            maximum=values[-1],
            mean=total / len(values),
            p50=_percentile(values, 50.0),
            p95=_percentile(values, 95.0),
            p99=_percentile(values, 99.0),
        )

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[Span]:
        """Create and record a nested tracing span around a code block."""
        parent = _active_span_var.get()
        trace_id = parent.trace_id if parent else uuid.uuid4().hex
        current = Span(
            name=name,
            trace_id=trace_id,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent.span_id if parent else None,
            attributes=dict(attributes),
        )
        token = _active_span_var.set(current)
        try:
            yield current
        except BaseException as exc:
            current.record_exception(exc)
            raise
        finally:
            current.end()
            _active_span_var.reset(token)
            if self.enabled:
                with self._lock:
                    self._spans.append(current)
                if current.duration_ms is not None:
                    self.observe("span.duration_ms", current.duration_ms, {"name": name})

    def recent_spans(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return serialized copies of the most recent tracing spans."""
        with self._lock:
            items = list(self._spans)[-limit:]
        return [s.to_dict() for s in items]

    def snapshot(self) -> dict[str, Any]:
        """Return a complete snapshot of collected metrics and span counts."""
        with self._lock:
            counters = {
                f"{name}{dict(lbls)}": val for (name, lbls), val in sorted(self._counters.items())
            }
            gauges = {
                f"{name}{dict(lbls)}": val for (name, lbls), val in sorted(self._gauges.items())
            }
            hist_keys = list(self._histograms.keys())
            span_count = len(self._spans)
        histograms = {
            f"{name}{dict(lbls)}": summary.to_dict()
            for name, lbls in sorted(hist_keys)
            if (summary := self.summarize_histogram(name, dict(lbls))) is not None
        }
        return {
            "enabled": self.enabled,
            "counters": counters,
            "gauges": gauges,
            "histograms": histograms,
            "span_count": span_count,
        }

    def reset(self) -> None:
        """Clear all recorded metrics and spans."""
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()
            self._spans.clear()
