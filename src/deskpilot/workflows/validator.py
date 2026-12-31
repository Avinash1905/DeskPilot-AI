"""Static workflow linter, dependency checker, and cycle validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re

from deskpilot.workflows.base import StepType, WorkflowDefinition

_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")


class Severity(str, Enum):
    """Diagnostic severity levels emitted by ``WorkflowValidator``."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class LintIssue:
    """Single validation or lint finding associated with a workflow."""

    code: str
    severity: Severity
    message: str
    step_id: str | None = None

    def format(self) -> str:
        """Return a human-readable single-line diagnostic message."""
        location = f" [{self.step_id}]" if self.step_id else ""
        return f"{self.severity.value.upper()} {self.code}{location}: {self.message}"


@dataclass(slots=True)
class LintReport:
    """Collection of diagnostics emitted for a single workflow validation pass."""

    workflow_id: str
    issues: list[LintIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[LintIssue]:
        """Return only error-severity diagnostics."""
        return [i for i in self.issues if i.severity == Severity.ERROR]

    @property
    def warnings(self) -> list[LintIssue]:
        """Return only warning-severity diagnostics."""
        return [i for i in self.issues if i.severity == Severity.WARNING]

    @property
    def is_valid(self) -> bool:
        """Return True when no error-severity issues were detected."""
        return not self.errors


class WorkflowValidator:
    """Performs structural, cycle, reachability, and best-practice checks on workflows."""

    def __init__(self, *, max_steps: int = 200, max_timeout_seconds: float = 3600.0) -> None:
        self._max_steps = max_steps
        self._max_timeout = max_timeout_seconds

    def validate(self, workflow: WorkflowDefinition) -> LintReport:
        """Run all validation and lint rules and return a ``LintReport``."""
        issues: list[LintIssue] = []

        if not workflow.workflow_id or not _ID_PATTERN.match(workflow.workflow_id):
            issues.append(
                LintIssue(
                    "WF001",
                    Severity.ERROR,
                    f"Invalid workflow_id '{workflow.workflow_id}'",
                )
            )
        if not workflow.name.strip():
            issues.append(LintIssue("WF002", Severity.WARNING, "Workflow name is empty"))
        if not workflow.steps:
            issues.append(LintIssue("WF003", Severity.ERROR, "Workflow contains no steps"))
            return LintReport(workflow_id=workflow.workflow_id, issues=issues)
        if len(workflow.steps) > self._max_steps:
            issues.append(
                LintIssue(
                    "WF004",
                    Severity.WARNING,
                    f"Workflow has {len(workflow.steps)} steps (recommended <= {self._max_steps})",
                )
            )

        seen_ids: set[str] = set()
        for step in workflow.steps:
            if not _ID_PATTERN.match(step.step_id):
                issues.append(
                    LintIssue("ST001", Severity.ERROR, "Invalid step_id format", step.step_id)
                )
            if step.step_id in seen_ids:
                issues.append(
                    LintIssue("ST002", Severity.ERROR, "Duplicate step_id", step.step_id)
                )
            seen_ids.add(step.step_id)

            if step.step_type == StepType.ACTION and not step.action.strip():
                issues.append(
                    LintIssue("ST003", Severity.WARNING, "Action step has empty action name", step.step_id)
                )
            if step.timeout_seconds <= 0:
                issues.append(
                    LintIssue("ST004", Severity.ERROR, "timeout_seconds must be positive", step.step_id)
                )
            elif step.timeout_seconds > self._max_timeout:
                issues.append(
                    LintIssue(
                        "ST005",
                        Severity.WARNING,
                        f"timeout_seconds ({step.timeout_seconds}s) exceeds {self._max_timeout}s",
                        step.step_id,
                    )
                )
            if step.max_retries < 0:
                issues.append(
                    LintIssue("ST006", Severity.ERROR, "max_retries cannot be negative", step.step_id)
                )
            if step.step_id in step.depends_on:
                issues.append(
                    LintIssue("DG001", Severity.ERROR, "Step cannot depend on itself", step.step_id)
                )

        dep_graph = workflow.dependency_graph()
        for target, deps in dep_graph.items():
            if target not in seen_ids:
                issues.append(
                    LintIssue("DG002", Severity.ERROR, f"Edge references unknown step '{target}'")
                )
                continue
            for dep in deps:
                if dep not in seen_ids:
                    issues.append(
                        LintIssue(
                            "DG003",
                            Severity.ERROR,
                            f"Depends on unknown step '{dep}'",
                            target,
                        )
                    )

        cycle = self._find_cycle(seen_ids, dep_graph)
        if cycle:
            issues.append(
                LintIssue(
                    "DG004",
                    Severity.ERROR,
                    f"Dependency cycle detected: {' -> '.join(cycle)}",
                )
            )

        roots = [sid for sid in seen_ids if not dep_graph.get(sid)]
        if not roots and seen_ids and not cycle:
            issues.append(LintIssue("DG005", Severity.ERROR, "Workflow has no root entry step"))
        elif len(seen_ids) > 1:
            dependents: dict[str, set[str]] = {sid: set() for sid in seen_ids}
            for target, deps in dep_graph.items():
                if target in seen_ids:
                    for dep in deps:
                        if dep in seen_ids:
                            dependents[dep].add(target)
            isolated = [
                sid
                for sid in sorted(seen_ids)
                if not dep_graph.get(sid) and not dependents.get(sid)
            ]
            for sid in isolated:
                issues.append(
                    LintIssue(
                        "LN001",
                        Severity.INFO,
                        "Step is isolated (no dependencies or dependents)",
                        sid,
                    )
                )

        return LintReport(workflow_id=workflow.workflow_id, issues=issues)

    @staticmethod
    def _find_cycle(step_ids: set[str], dep_graph: dict[str, set[str]]) -> list[str]:
        """Use DFS 3-color traversal to return a cycle path if one exists."""
        state: dict[str, int] = {}
        stack: list[str] = []

        def dfs(node: str) -> list[str]:
            state[node] = 1
            stack.append(node)
            for dep in sorted(dep_graph.get(node, ())):
                if dep not in step_ids:
                    continue
                if state.get(dep, 0) == 0:
                    found = dfs(dep)
                    if found:
                        return found
                elif state.get(dep) == 1:
                    idx = stack.index(dep)
                    return stack[idx:] + [dep]
            stack.pop()
            state[node] = 2
            return []

        for sid in sorted(step_ids):
            if state.get(sid, 0) == 0:
                found = dfs(sid)
                if found:
                    return found
        return []
