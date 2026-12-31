"""5-field cron expression parser and workflow job scheduler."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from deskpilot.workflows.base import WorkflowValidationError

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}


def _parse_token(token: str, minimum: int, maximum: int, names: dict[str, int] | None) -> int:
    lowered = token.strip().lower()
    if names and lowered in names:
        return names[lowered]
    try:
        value = int(lowered)
    except ValueError as exc:
        raise WorkflowValidationError(f"Invalid cron token '{token}'") from exc
    if value < minimum or value > maximum:
        raise WorkflowValidationError(
            f"Cron value {value} out of allowed range [{minimum}, {maximum}]"
        )
    return value


@dataclass(frozen=True, slots=True)
class CronField:
    """Compiled set of valid integer values for a single cron field."""

    raw: str
    values: frozenset[int]
    minimum: int
    maximum: int

    def matches(self, value: int) -> bool:
        """Return True when ``value`` is permitted by this field."""
        return value in self.values

    @classmethod
    def parse(
        cls,
        raw: str,
        minimum: int,
        maximum: int,
        names: dict[str, int] | None = None,
    ) -> CronField:
        """Parse a single cron field expression supporting ``*``, lists, ranges, and steps."""
        allowed: set[int] = set()
        for part in raw.split(","):
            part = part.strip()
            if not part:
                raise WorkflowValidationError(f"Empty cron segment in '{raw}'")
            step = 1
            if "/" in part:
                base, step_str = part.split("/", 1)
                try:
                    step = int(step_str)
                except ValueError as exc:
                    raise WorkflowValidationError(f"Invalid cron step '{step_str}'") from exc
                if step <= 0:
                    raise WorkflowValidationError("Cron step must be positive")
            else:
                base = part

            if base == "*":
                start, end = minimum, maximum
            elif "-" in base:
                lo_str, hi_str = base.split("-", 1)
                start = _parse_token(lo_str, minimum, maximum, names)
                end = _parse_token(hi_str, minimum, maximum, names)
                if start > end:
                    raise WorkflowValidationError(f"Invalid cron range '{base}'")
            else:
                start = _parse_token(base, minimum, maximum, names)
                end = maximum if "/" in part else start

            for val in range(start, end + 1, step):
                allowed.add(val)

        return cls(raw=raw, values=frozenset(allowed), minimum=minimum, maximum=maximum)


@dataclass(frozen=True, slots=True)
class CronExpression:
    """Parsed 5-field cron schedule (minute hour dom month dow)."""

    expression: str
    minute: CronField
    hour: CronField
    day_of_month: CronField
    month: CronField
    day_of_week: CronField

    @classmethod
    def parse(cls, expression: str) -> CronExpression:
        """Parse a standard 5-field cron string or alias (``@daily``, ``@hourly``)."""
        aliases = {
            "@hourly": "0 * * * *",
            "@daily": "0 0 * * *",
            "@weekly": "0 0 * * 0",
            "@monthly": "0 0 1 * *",
        }
        normalized = aliases.get(expression.strip().lower(), expression.strip())
        fields = normalized.split()
        if len(fields) != 5:
            raise WorkflowValidationError(
                f"Expected 5 cron fields in '{expression}', got {len(fields)}"
            )
        return cls(
            expression=expression,
            minute=CronField.parse(fields[0], 0, 59),
            hour=CronField.parse(fields[1], 0, 23),
            day_of_month=CronField.parse(fields[2], 1, 31),
            month=CronField.parse(fields[3], 1, 12, _MONTH_NAMES),
            day_of_week=CronField.parse(fields[4], 0, 6, _DOW_NAMES),
        )

    def matches(self, dt: datetime) -> bool:
        """Return True if ``dt`` falls on a scheduled minute."""
        cron_dow = (dt.weekday() + 1) % 7
        return (
            self.minute.matches(dt.minute)
            and self.hour.matches(dt.hour)
            and self.day_of_month.matches(dt.day)
            and self.month.matches(dt.month)
            and self.day_of_week.matches(cron_dow)
        )

    def next_after(self, start: datetime, *, max_years: int = 4) -> datetime:
        """Compute the next UTC datetime strictly after ``start`` matching this schedule."""
        current = (start + timedelta(minutes=1)).replace(second=0, microsecond=0)
        limit = start + timedelta(days=366 * max_years)

        while current <= limit:
            if not self.month.matches(current.month):
                if current.month == 12:
                    current = current.replace(year=current.year + 1, month=1, day=1, hour=0, minute=0)
                else:
                    current = current.replace(month=current.month + 1, day=1, hour=0, minute=0)
                continue
            cron_dow = (current.weekday() + 1) % 7
            if not self.day_of_month.matches(current.day) or not self.day_of_week.matches(cron_dow):
                current = (current + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if not self.hour.matches(current.hour):
                current = (current + timedelta(hours=1)).replace(minute=0)
                continue
            if not self.minute.matches(current.minute):
                current += timedelta(minutes=1)
                continue
            return current
        raise WorkflowValidationError(f"No matching execution time found for '{self.expression}'")


@dataclass(slots=True)
class ScheduledJob:
    """Registered workflow schedule entry tracked by ``CronScheduler``."""

    job_id: str
    workflow_id: str
    schedule: CronExpression
    callback: Callable[[str], None] | None = None
    enabled: bool = True
    last_run: datetime | None = None
    next_run: datetime | None = None
    run_count: int = 0
    metadata: dict[str, object] = field(default_factory=dict)


class CronScheduler:
    """Deterministic cron scheduler that identifies and triggers due workflow jobs."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._jobs: dict[str, ScheduledJob] = {}

    def add_job(
        self,
        job_id: str,
        workflow_id: str,
        cron_expression: str,
        *,
        callback: Callable[[str], None] | None = None,
        enabled: bool = True,
        now: datetime | None = None,
    ) -> ScheduledJob:
        """Register a cron job and initialize its next execution timestamp."""
        expr = CronExpression.parse(cron_expression)
        base = now or self._clock()
        job = ScheduledJob(
            job_id=job_id,
            workflow_id=workflow_id,
            schedule=expr,
            callback=callback,
            enabled=enabled,
            next_run=expr.next_after(base) if enabled else None,
        )
        self._jobs[job_id] = job
        return job

    def remove_job(self, job_id: str) -> bool:
        """Unregister a job by ID, returning True if it was present."""
        return self._jobs.pop(job_id, None) is not None

    def get_job(self, job_id: str) -> ScheduledJob | None:
        """Look up a registered job by ID."""
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[ScheduledJob]:
        """Return all registered jobs sorted by job ID."""
        return [self._jobs[jid] for jid in sorted(self._jobs)]

    def tick(self, now: datetime | None = None) -> list[ScheduledJob]:
        """Execute every enabled job whose ``next_run`` is at or before ``now``."""
        current = now or self._clock()
        executed: list[ScheduledJob] = []
        for job in self.list_jobs():
            if not job.enabled:
                continue
            if job.next_run is None:
                job.next_run = job.schedule.next_after(current)
            if job.next_run <= current:
                job.last_run = current
                job.run_count += 1
                job.next_run = job.schedule.next_after(current)
                if job.callback is not None:
                    job.callback(job.workflow_id)
                executed.append(job)
        return executed
