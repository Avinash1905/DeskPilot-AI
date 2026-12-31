"""Focus timer and Pomodoro session controller for DeskPilot-AI."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable


class TimerState(str, Enum):
    """Runtime states for the focus timer."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"


class PhaseKind(str, Enum):
    """Pomodoro interval types."""

    FOCUS = "focus"
    SHORT_BREAK = "short_break"
    LONG_BREAK = "long_break"


@dataclass(frozen=True)
class PomodoroConfig:
    """Duration configuration (in seconds) for Pomodoro cycling."""

    focus_seconds: int = 25 * 60
    short_break_seconds: int = 5 * 60
    long_break_seconds: int = 15 * 60
    cycles_before_long_break: int = 4

    def __post_init__(self) -> None:
        if self.focus_seconds <= 0 or self.short_break_seconds <= 0 or self.long_break_seconds <= 0:
            raise ValueError("All Pomodoro durations must be positive integers.")
        if self.cycles_before_long_break < 1:
            raise ValueError("cycles_before_long_break must be >= 1.")

    def duration_for(self, phase: PhaseKind) -> int:
        """Return configured duration in seconds for a phase."""
        if phase == PhaseKind.FOCUS:
            return self.focus_seconds
        if phase == PhaseKind.SHORT_BREAK:
            return self.short_break_seconds
        return self.long_break_seconds


@dataclass(frozen=True)
class TimerSnapshot:
    """Immutable view of the current timer status."""

    state: TimerState
    phase: PhaseKind
    label: str
    duration_seconds: float
    remaining_seconds: float
    completed_focus_cycles: int

    @property
    def formatted_remaining(self) -> str:
        """Format remaining time as MM:SS."""
        total = max(0, int(round(self.remaining_seconds)))
        minutes, seconds = divmod(total, 60)
        return f"{minutes:02d}:{seconds:02d}"

    @property
    def progress(self) -> float:
        """Return completion ratio in [0.0, 1.0]."""
        if self.duration_seconds <= 0:
            return 1.0
        elapsed = self.duration_seconds - self.remaining_seconds
        return max(0.0, min(1.0, elapsed / self.duration_seconds))


@dataclass(frozen=True)
class SessionRecord:
    """Completed timer interval recorded for analytics."""

    phase: str
    label: str
    duration_seconds: int
    completed_at: str


class FocusTimer:
    """Countdown timer supporting Pomodoro cycles and session tracking."""

    def __init__(
        self,
        config: PomodoroConfig | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._config = config or PomodoroConfig()
        self._clock = clock
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        self._state = TimerState.IDLE
        self._phase = PhaseKind.FOCUS
        self._label = "Focus session"
        self._duration = float(self._config.focus_seconds)
        self._remaining = self._duration
        self._started_at: float | None = None
        self._completed_focus = 0
        self._sessions: list[SessionRecord] = []

    @property
    def config(self) -> PomodoroConfig:
        """Return active Pomodoro configuration."""
        return self._config

    @property
    def sessions(self) -> list[SessionRecord]:
        """Return recorded completed sessions."""
        return list(self._sessions)

    def start(
        self,
        *,
        label: str | None = None,
        duration_seconds: int | None = None,
        phase: PhaseKind | None = None,
    ) -> TimerSnapshot:
        """Start a new countdown or begin the configured phase."""
        if phase is not None:
            self._phase = phase
        if label is not None:
            self._label = label.strip() or self._phase.value.replace("_", " ").title()
        if duration_seconds is not None:
            if duration_seconds <= 0:
                raise ValueError("duration_seconds must be positive.")
            self._duration = float(duration_seconds)
        else:
            self._duration = float(self._config.duration_for(self._phase))
        self._remaining = self._duration
        self._started_at = self._clock()
        self._state = TimerState.RUNNING
        return self.snapshot()

    def pause(self) -> TimerSnapshot:
        """Pause a running timer while preserving remaining time."""
        self.tick()
        if self._state != TimerState.RUNNING:
            raise RuntimeError(f"Cannot pause timer in state {self._state.value}.")
        self._state = TimerState.PAUSED
        self._started_at = None
        return self.snapshot()

    def resume(self) -> TimerSnapshot:
        """Resume a paused timer."""
        if self._state != TimerState.PAUSED:
            raise RuntimeError(f"Cannot resume timer in state {self._state.value}.")
        self._started_at = self._clock()
        self._state = TimerState.RUNNING
        return self.snapshot()

    def reset(self) -> TimerSnapshot:
        """Reset the current phase back to idle."""
        self._state = TimerState.IDLE
        self._duration = float(self._config.duration_for(self._phase))
        self._remaining = self._duration
        self._started_at = None
        return self.snapshot()

    def tick(self) -> TimerSnapshot:
        """Advance timer accounting using the injected monotonic clock."""
        if self._state == TimerState.RUNNING and self._started_at is not None:
            now = self._clock()
            elapsed = max(0.0, now - self._started_at)
            self._started_at = now
            self._remaining = max(0.0, self._remaining - elapsed)
            if self._remaining == 0.0:
                self._finish_current_phase()
        return self.snapshot()

    def advance_phase(self, *, auto_start: bool = False) -> TimerSnapshot:
        """Transition to the next Pomodoro phase."""
        if self._phase == PhaseKind.FOCUS:
            next_phase = (
                PhaseKind.LONG_BREAK
                if self._completed_focus > 0
                and self._completed_focus % self._config.cycles_before_long_break == 0
                else PhaseKind.SHORT_BREAK
            )
        else:
            next_phase = PhaseKind.FOCUS
        self._phase = next_phase
        self._label = next_phase.value.replace("_", " ").title()
        self._duration = float(self._config.duration_for(next_phase))
        self._remaining = self._duration
        if auto_start:
            self._started_at = self._clock()
            self._state = TimerState.RUNNING
        else:
            self._started_at = None
            self._state = TimerState.IDLE
        return self.snapshot()

    def snapshot(self) -> TimerSnapshot:
        """Return an immutable snapshot without mutating state."""
        rem = self._remaining
        if self._state == TimerState.RUNNING and self._started_at is not None:
            rem = max(0.0, self._remaining - max(0.0, self._clock() - self._started_at))
        return TimerSnapshot(
            state=self._state,
            phase=self._phase,
            label=self._label,
            duration_seconds=self._duration,
            remaining_seconds=rem,
            completed_focus_cycles=self._completed_focus,
        )

    def total_focus_seconds(self) -> int:
        """Return cumulative completed focus duration in seconds."""
        return sum(
            s.duration_seconds for s in self._sessions if s.phase == PhaseKind.FOCUS.value
        )

    def save_sessions(self, path: Path) -> Path:
        """Write completed session records to a JSON file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(s) for s in self._sessions]
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def load_sessions(self, path: Path) -> int:
        """Load session history from JSON and return number of records."""
        data = json.loads(path.read_text(encoding="utf-8"))
        self._sessions = [SessionRecord(**item) for item in data]
        self._completed_focus = sum(
            1 for s in self._sessions if s.phase == PhaseKind.FOCUS.value
        )
        return len(self._sessions)

    def _finish_current_phase(self) -> None:
        self._state = TimerState.COMPLETED
        self._started_at = None
        if self._phase == PhaseKind.FOCUS:
            self._completed_focus += 1
        self._sessions.append(
            SessionRecord(
                phase=self._phase.value,
                label=self._label,
                duration_seconds=int(round(self._duration)),
                completed_at=self._wall_clock().isoformat(timespec="seconds"),
            )
        )
