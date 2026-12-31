"""Daily briefing generator summarizing DeskPilot workflow activity and schedule."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from deskpilot.workflows.base import WorkflowStatus
from deskpilot.workflows.history import RunHistoryStore
from deskpilot.workflows.scheduler import CronScheduler


@dataclass(frozen=True, slots=True)
class BriefingConfig:
    """Options controlling the scope and formatting of a daily briefing."""

    title: str = "DeskPilot Daily Briefing"
    lookback_hours: int = 24
    upcoming_hours: int = 24
    max_failures: int = 5
    include_healthy_summary: bool = True


@dataclass(slots=True)
class BriefingSection:
    """Logical section inside a generated ``DailyBriefing``."""

    heading: str
    items: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class DailyBriefing:
    """Structured briefing deliverable with Markdown and plain-text renderers."""

    title: str
    generated_at: datetime
    sections: list[BriefingSection]
    summary_stats: dict[str, Any] = field(default_factory=dict)

    def to_markdown(self) -> str:
        """Render the briefing as clean Markdown."""
        lines = [
            f"# {self.title}",
            "",
            f"_Generated: {self.generated_at.strftime('%Y-%m-%d %H:%M UTC')}_",
            "",
        ]
        if self.summary_stats:
            stats = " | ".join(f"**{k}**: {v}" for k, v in self.summary_stats.items())
            lines.extend([stats, ""])
        for section in self.sections:
            lines.append(f"## {section.heading}")
            if section.items:
                for item in section.items:
                    lines.append(f"- {item}")
            else:
                lines.append("- None")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def to_plain_text(self) -> str:
        """Render the briefing as compact plain text suitable for notifications."""
        lines = [self.title, "=" * len(self.title)]
        for section in self.sections:
            lines.append(f"\n{section.heading}:")
            if section.items:
                lines.extend(f"  * {item}" for item in section.items)
            else:
                lines.append("  * None")
        return "\n".join(lines) + "\n"


class BriefingGenerator:
    """Builds daily briefings from run history, scheduled jobs, and custom notes."""

    def __init__(
        self,
        *,
        history: RunHistoryStore | None = None,
        scheduler: CronScheduler | None = None,
        config: BriefingConfig | None = None,
    ) -> None:
        self._history = history
        self._scheduler = scheduler
        self._config = config or BriefingConfig()

    def generate(
        self,
        *,
        now: datetime | None = None,
        notes: list[str] | None = None,
        highlights: dict[str, list[str]] | None = None,
    ) -> DailyBriefing:
        """Compile a ``DailyBriefing`` for the configured time window."""
        current = now or datetime.now(timezone.utc)
        since = current - timedelta(hours=self._config.lookback_hours)
        until = current + timedelta(hours=self._config.upcoming_hours)

        sections: list[BriefingSection] = []
        summary_stats: dict[str, Any] = {}

        if self._history is not None:
            recent = self._history.query(since=since, limit=200)
            succeeded = sum(1 for r in recent if r.status == WorkflowStatus.SUCCEEDED)
            failed = [r for r in recent if r.status == WorkflowStatus.FAILED]
            partial = sum(1 for r in recent if r.status == WorkflowStatus.PARTIAL)
            total = len(recent)
            rate = f"{(succeeded / total * 100.0):.1f}%" if total else "n/a"
            summary_stats.update(
                {
                    "Runs": total,
                    "Succeeded": succeeded,
                    "Failed": len(failed),
                    "Partial": partial,
                    "Success Rate": rate,
                }
            )

            if self._config.include_healthy_summary:
                sections.append(
                    BriefingSection(
                        heading="Activity Overview",
                        items=[
                            f"{total} workflow runs in the last {self._config.lookback_hours}h",
                            f"{succeeded} succeeded, {partial} partial, {len(failed)} failed",
                        ],
                    )
                )

            if failed:
                failure_items = [
                    f"{rec.workflow_id} ({rec.run_id[:8]}): {rec.error or 'Unknown error'}"
                    for rec in failed[: self._config.max_failures]
                ]
                sections.append(BriefingSection(heading="Recent Failures", items=failure_items))

        if self._scheduler is not None:
            upcoming_items: list[str] = []
            for job in self._scheduler.list_jobs():
                if not job.enabled or job.next_run is None:
                    continue
                if current <= job.next_run <= until:
                    stamp = job.next_run.strftime("%Y-%m-%d %H:%M UTC")
                    upcoming_items.append(f"{job.workflow_id} (job '{job.job_id}') at {stamp}")
            sections.append(BriefingSection(heading="Upcoming Schedules", items=upcoming_items))

        if highlights:
            for heading, items in highlights.items():
                sections.append(BriefingSection(heading=heading, items=list(items)))

        if notes:
            sections.append(BriefingSection(heading="Notes & Reminders", items=list(notes)))

        return DailyBriefing(
            title=self._config.title,
            generated_at=current,
            sections=sections,
            summary_stats=summary_stats,
        )
