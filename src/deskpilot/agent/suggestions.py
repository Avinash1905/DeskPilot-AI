"""Context-aware proactive suggestion engine for DeskPilot-AI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class DesktopContext:
    """Snapshot of current desktop and workflow signals."""

    hour: int = 12
    overdue_todos: int = 0
    pending_todos: int = 0
    focus_timer_running: bool = False
    minutes_since_break: int = 0
    unsaved_notes: int = 0
    workspace_dirty_files: int = 0
    recent_errors: int = 0
    active_tags: tuple[str, ...] = ()
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Suggestion:
    """Single actionable recommendation emitted by SuggestionEngine."""

    suggestion_id: str
    title: str
    reason: str
    action: str
    priority: int
    confidence: float = 0.8
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class SuggestionRule:
    """Declarative rule mapping DesktopContext signals to an optional Suggestion."""

    rule_id: str
    evaluator: Callable[[DesktopContext], Suggestion | None]
    enabled: bool = True


class SuggestionEngine:
    """Evaluates rules against DesktopContext and ranks non-dismissed suggestions."""

    def __init__(self, *, load_defaults: bool = True) -> None:
        self._rules: dict[str, SuggestionRule] = {}
        self._dismissed: set[str] = set()
        if load_defaults:
            self._register_defaults()

    def register_rule(self, rule: SuggestionRule, *, overwrite: bool = True) -> None:
        """Add or replace a suggestion rule."""
        if not overwrite and rule.rule_id in self._rules:
            raise ValueError(f"Rule already exists: {rule.rule_id}")
        self._rules[rule.rule_id] = rule

    def set_enabled(self, rule_id: str, enabled: bool) -> None:
        """Enable or disable a registered rule."""
        if rule_id not in self._rules:
            raise KeyError(f"Unknown suggestion rule: {rule_id}")
        current = self._rules[rule_id]
        self._rules[rule_id] = SuggestionRule(
            rule_id=current.rule_id,
            evaluator=current.evaluator,
            enabled=enabled,
        )

    def dismiss(self, suggestion_id: str) -> None:
        """Suppress a suggestion ID from future output."""
        self._dismissed.add(suggestion_id)

    def reset_dismissed(self) -> None:
        """Restore all previously dismissed suggestions."""
        self._dismissed.clear()

    def suggest(self, context: DesktopContext, *, limit: int = 5) -> list[Suggestion]:
        """Evaluate enabled rules and return top-ranked suggestions."""
        candidates: dict[str, Suggestion] = {}
        for rule in self._rules.values():
            if not rule.enabled:
                continue
            item = rule.evaluator(context)
            if item is None or item.suggestion_id in self._dismissed:
                continue
            existing = candidates.get(item.suggestion_id)
            if existing is None or (item.priority, item.confidence) > (existing.priority, existing.confidence):
                candidates[item.suggestion_id] = item
        ranked = sorted(
            candidates.values(),
            key=lambda s: (-s.priority, -s.confidence, s.suggestion_id),
        )
        return ranked[: max(1, limit)]

    def _register_defaults(self) -> None:
        rules = (
            SuggestionRule("overdue_todos", self._rule_overdue),
            SuggestionRule("take_break", self._rule_break),
            SuggestionRule("start_focus", self._rule_focus),
            SuggestionRule("snapshot_workspace", self._rule_snapshot),
            SuggestionRule("inspect_errors", self._rule_errors),
            SuggestionRule("daily_review", self._rule_daily_review),
        )
        for rule in rules:
            self.register_rule(rule)

    @staticmethod
    def _rule_overdue(ctx: DesktopContext) -> Suggestion | None:
        if ctx.overdue_todos <= 0:
            return None
        return Suggestion(
            suggestion_id="review_overdue_todos",
            title=f"Review {ctx.overdue_todos} overdue task(s)",
            reason="Overdue items are accumulating in your todo list.",
            action="todos.list(overdue_only=True)",
            priority=90,
            confidence=0.95,
            tags=("todos", "urgency"),
        )

    @staticmethod
    def _rule_break(ctx: DesktopContext) -> Suggestion | None:
        if ctx.minutes_since_break < 60:
            return None
        return Suggestion(
            suggestion_id="take_short_break",
            title="Take a 5-minute break",
            reason=f"You have worked {ctx.minutes_since_break} minutes without a break.",
            action="timers.start(phase='short_break')",
            priority=80,
            confidence=0.88,
            tags=("wellness", "timer"),
        )

    @staticmethod
    def _rule_focus(ctx: DesktopContext) -> Suggestion | None:
        if ctx.focus_timer_running or ctx.pending_todos <= 0:
            return None
        return Suggestion(
            suggestion_id="start_focus_block",
            title="Start a 25-minute focus session",
            reason=f"You have {ctx.pending_todos} pending task(s) and no active timer.",
            action="timers.start(phase='focus')",
            priority=60,
            confidence=0.75,
            tags=("focus", "timer"),
        )

    @staticmethod
    def _rule_snapshot(ctx: DesktopContext) -> Suggestion | None:
        if ctx.workspace_dirty_files < 5:
            return None
        return Suggestion(
            suggestion_id="create_safety_snapshot",
            title="Back up modified workspace files",
            reason=f"{ctx.workspace_dirty_files} files have changed since the last snapshot.",
            action="snapshots.create(label='auto-safety')",
            priority=70,
            confidence=0.82,
            tags=("safety", "backup"),
        )

    @staticmethod
    def _rule_errors(ctx: DesktopContext) -> Suggestion | None:
        if ctx.recent_errors < 2:
            return None
        return Suggestion(
            suggestion_id="investigate_recent_errors",
            title="Inspect recent tool errors",
            reason=f"Observed {ctx.recent_errors} recent errors in the active workflow.",
            action="agent.inspect_audit()",
            priority=85,
            confidence=0.9,
            tags=("reliability", "debug"),
        )

    @staticmethod
    def _rule_daily_review(ctx: DesktopContext) -> Suggestion | None:
        if not (17 <= ctx.hour <= 21) or ctx.unsaved_notes == 0:
            return None
        return Suggestion(
            suggestion_id="evening_note_review",
            title="Tidy up today's quick notes",
            reason=f"{ctx.unsaved_notes} note(s) updated today could be consolidated.",
            action="notes.daily_note()",
            priority=50,
            confidence=0.7,
            tags=("notes", "review"),
        )
