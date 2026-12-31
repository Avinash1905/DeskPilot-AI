"""Dry-run action diff simulator previewing mutations before execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import difflib
from enum import Enum
from pathlib import Path
from typing import Any


class ActionKind(str, Enum):
    """Supported mutating actions previewed by ``DryRunSimulator``."""

    CREATE_FILE = "create_file"
    MODIFY_FILE = "modify_file"
    DELETE_FILE = "delete_file"
    MOVE_FILE = "move_file"
    RUN_COMMAND = "run_command"


@dataclass(frozen=True, slots=True)
class PlannedAction:
    """Proposed action submitted to ``DryRunSimulator`` for side-effect-free preview."""

    kind: ActionKind
    target: str
    content: str | None = None
    destination: str | None = None
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FileDiff:
    """Unified diff summary computed for a single simulated action."""

    action: PlannedAction
    unified_diff: str
    lines_added: int
    lines_removed: int
    destructive: bool
    note: str = ""


@dataclass(slots=True)
class DryRunReport:
    """Aggregate preview report produced after simulating a batch of planned actions."""

    diffs: list[FileDiff] = field(default_factory=list)
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def total_added(self) -> int:
        """Return total lines added across all simulated diffs."""
        return sum(d.lines_added for d in self.diffs)

    @property
    def total_removed(self) -> int:
        """Return total lines removed across all simulated diffs."""
        return sum(d.lines_removed for d in self.diffs)

    @property
    def destructive_count(self) -> int:
        """Return the number of destructive actions in the plan."""
        return sum(1 for d in self.diffs if d.destructive)

    def summary(self) -> str:
        """Render a concise Markdown summary of the dry-run plan."""
        lines = [
            f"Dry-run preview: {len(self.diffs)} action(s), "
            f"+{self.total_added}/-{self.total_removed} lines, "
            f"{self.destructive_count} destructive",
            "",
        ]
        for idx, item in enumerate(self.diffs, start=1):
            marker = " [DESTRUCTIVE]" if item.destructive else ""
            lines.append(
                f"{idx}. {item.action.kind.value}: `{item.action.target}`{marker}"
            )
            if item.note:
                lines.append(f"   Note: {item.note}")
            if item.unified_diff:
                lines.append("```diff")
                lines.append(item.unified_diff.rstrip())
                lines.append("```")
        return "\n".join(lines).rstrip() + "\n"


def _compute_unified(old_text: str, new_text: str, label: str) -> tuple[str, int, int]:
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
        )
    )
    added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))
    return "".join(diff_lines), added, removed


class DryRunSimulator:
    """Computes diffs against disk or an in-memory virtual filesystem without mutating state."""

    def __init__(self, *, virtual_files: dict[str, str] | None = None) -> None:
        self._virtual_files = dict(virtual_files) if virtual_files is not None else None

    def simulate(self, actions: list[PlannedAction]) -> DryRunReport:
        """Simulate a sequence of planned actions, tracking chained in-memory edits."""
        staged: dict[str, str | None] = {}
        diffs: list[FileDiff] = []

        for action in actions:
            diff = self._simulate_one(action, staged)
            diffs.append(diff)
        return DryRunReport(diffs=diffs)

    def _read_current(self, target: str, staged: dict[str, str | None]) -> tuple[bool, str]:
        if target in staged:
            val = staged[target]
            return (val is not None), (val or "")
        if self._virtual_files is not None:
            if target in self._virtual_files:
                return True, self._virtual_files[target]
            return False, ""
        path = Path(target)
        if path.exists() and path.is_file():
            try:
                return True, path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False, ""
        return False, ""

    def _simulate_one(self, action: PlannedAction, staged: dict[str, str | None]) -> FileDiff:
        if action.kind == ActionKind.CREATE_FILE:
            exists, current = self._read_current(action.target, staged)
            new_content = action.content or ""
            unified, added, removed = _compute_unified(current, new_content, action.target)
            staged[action.target] = new_content
            note = "Overwrites existing file" if exists else "Creates new file"
            return FileDiff(action, unified, added, removed, destructive=exists, note=note)

        if action.kind == ActionKind.MODIFY_FILE:
            exists, current = self._read_current(action.target, staged)
            new_content = action.content if action.content is not None else current
            unified, added, removed = _compute_unified(current, new_content, action.target)
            staged[action.target] = new_content
            note = "Updates file contents" if exists else "File missing; would create"
            return FileDiff(action, unified, added, removed, destructive=False, note=note)

        if action.kind == ActionKind.DELETE_FILE:
            exists, current = self._read_current(action.target, staged)
            unified, added, removed = _compute_unified(current, "", action.target) if exists else ("", 0, 0)
            staged[action.target] = None
            note = "Deletes existing file" if exists else "Target does not exist (no-op)"
            return FileDiff(action, unified, added, removed, destructive=exists, note=note)

        if action.kind == ActionKind.MOVE_FILE:
            exists, current = self._read_current(action.target, staged)
            dest = action.destination or ""
            staged[action.target] = None
            if dest:
                staged[dest] = current
            note = f"Moves '{action.target}' -> '{dest}'" if exists else "Source missing (no-op)"
            return FileDiff(action, "", 0, 0, destructive=exists, note=note)

        return FileDiff(
            action=action,
            unified_diff="",
            lines_added=0,
            lines_removed=0,
            destructive=True,
            note=f"Would execute command: {action.target}",
        )
