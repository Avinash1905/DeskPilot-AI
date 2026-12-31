"""Async priority job queue and dead-letter store for DeskPilot workflows."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, IntEnum
import heapq
from typing import Any
import uuid


class JobPriority(IntEnum):
    """Execution priority levels (lower numeric value runs earlier)."""

    CRITICAL = 0
    HIGH = 10
    NORMAL = 20
    LOW = 30


class JobState(str, Enum):
    """Lifecycle states of a queued workflow job."""

    QUEUED = "queued"
    LEASED = "leased"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD_LETTERED = "dead_lettered"


@dataclass(slots=True)
class QueuedJob:
    """Unit of asynchronous workflow work managed by ``AsyncJobQueue``."""

    workflow_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    priority: JobPriority = JobPriority.NORMAL
    max_attempts: int = 3
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    attempts: int = 0
    state: JobState = JobState.QUEUED
    enqueued_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_error: str | None = None


@dataclass(slots=True)
class DeadLetterEntry:
    """Failed job archived in the dead-letter store for inspection or replay."""

    job: QueuedJob
    reason: str
    dead_lettered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    replayed_count: int = 0


class DeadLetterStore:
    """In-memory bounded store for exhausted workflow jobs."""

    def __init__(self, *, max_entries: int = 500) -> None:
        self._max_entries = max_entries
        self._entries: dict[str, DeadLetterEntry] = {}

    def record(self, job: QueuedJob, reason: str) -> DeadLetterEntry:
        """Archive ``job`` with its terminal failure ``reason``."""
        job.state = JobState.DEAD_LETTERED
        job.last_error = reason
        entry = DeadLetterEntry(job=job, reason=reason)
        if len(self._entries) >= self._max_entries:
            oldest_key = next(iter(self._entries))
            self._entries.pop(oldest_key, None)
        self._entries[job.job_id] = entry
        return entry

    def get(self, job_id: str) -> DeadLetterEntry | None:
        """Return the dead-letter entry matching ``job_id`` if present."""
        return self._entries.get(job_id)

    def list_entries(self, *, workflow_id: str | None = None) -> list[DeadLetterEntry]:
        """List stored dead-letter entries, optionally filtered by workflow ID."""
        entries = list(self._entries.values())
        if workflow_id is not None:
            entries = [e for e in entries if e.job.workflow_id == workflow_id]
        return entries

    def pop_for_replay(self, job_id: str) -> QueuedJob | None:
        """Remove an entry and reset its job state so it can be re-enqueued."""
        entry = self._entries.pop(job_id, None)
        if entry is None:
            return None
        entry.replayed_count += 1
        job = entry.job
        job.state = JobState.QUEUED
        job.attempts = 0
        return job

    def clear(self) -> int:
        """Delete all dead-letter entries and return the count removed."""
        count = len(self._entries)
        self._entries.clear()
        return count

    def __len__(self) -> int:
        return len(self._entries)


class AsyncJobQueue:
    """Priority-ordered asyncio queue integrated with a ``DeadLetterStore``."""

    def __init__(self, *, dead_letter_store: DeadLetterStore | None = None) -> None:
        self._heap: list[tuple[int, int, QueuedJob]] = []
        self._seq = 0
        self._in_flight: dict[str, QueuedJob] = {}
        self._completed: dict[str, QueuedJob] = {}
        self._dlq = dead_letter_store or DeadLetterStore()
        self._condition = asyncio.Condition()

    @property
    def dead_letters(self) -> DeadLetterStore:
        """Expose the backing dead-letter store."""
        return self._dlq

    async def enqueue(self, job: QueuedJob) -> str:
        """Push ``job`` onto the priority queue and wake any waiting consumers."""
        async with self._condition:
            job.state = JobState.QUEUED
            self._seq += 1
            heapq.heappush(self._heap, (int(job.priority), self._seq, job))
            self._condition.notify()
            return job.job_id

    async def dequeue(self, *, timeout: float | None = None) -> QueuedJob | None:
        """Lease the highest-priority job, waiting up to ``timeout`` seconds if empty."""
        async with self._condition:
            if not self._heap:
                try:
                    await asyncio.wait_for(
                        self._condition.wait_for(lambda: bool(self._heap)),
                        timeout=timeout,
                    )
                except asyncio.TimeoutError:
                    return None
            _, _, job = heapq.heappop(self._heap)
            job.attempts += 1
            job.state = JobState.LEASED
            self._in_flight[job.job_id] = job
            return job

    async def ack(self, job_id: str) -> bool:
        """Mark an in-flight job as completed."""
        async with self._condition:
            job = self._in_flight.pop(job_id, None)
            if job is None:
                return False
            job.state = JobState.COMPLETED
            self._completed[job_id] = job
            return True

    async def nack(self, job_id: str, error: str) -> JobState | None:
        """Record a failed attempt; requeue if attempts remain or dead-letter otherwise."""
        async with self._condition:
            job = self._in_flight.pop(job_id, None)
            if job is None:
                return None
            job.last_error = error
            if job.attempts < job.max_attempts:
                job.state = JobState.QUEUED
                self._seq += 1
                heapq.heappush(self._heap, (int(job.priority), self._seq, job))
                self._condition.notify()
                return JobState.QUEUED
            self._dlq.record(job, error)
            return JobState.DEAD_LETTERED

    async def replay_dead_letter(self, job_id: str) -> bool:
        """Move a dead-lettered job back onto the active queue."""
        job = self._dlq.pop_for_replay(job_id)
        if job is None:
            return False
        await self.enqueue(job)
        return True

    def stats(self) -> dict[str, int]:
        """Return a snapshot of queue counters."""
        return {
            "queued": len(self._heap),
            "in_flight": len(self._in_flight),
            "completed": len(self._completed),
            "dead_lettered": len(self._dlq),
        }
