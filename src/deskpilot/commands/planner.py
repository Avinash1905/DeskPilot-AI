"""Multi-step action planner compiling Commands into ordered Task plans."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from deskpilot.core.exceptions import PlanningError
from deskpilot.core.models import Command, Step, StepRisk, Task, TaskStatus

StepBuilder = Callable[[Command], list[Step]]


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Validated execution plan wrapping a Task and its topological order."""

    task: Task
    execution_order: tuple[str, ...]
    max_risk: StepRisk
    requires_confirmation: bool


_RISK_ORDER: dict[StepRisk, int] = {
    StepRisk.SAFE: 0,
    StepRisk.LOW: 1,
    StepRisk.MODERATE: 2,
    StepRisk.HIGH: 3,
    StepRisk.DESTRUCTIVE: 4,
}


def highest_risk(steps: Sequence[Step]) -> StepRisk:
    """Return the highest StepRisk present among a sequence of steps."""
    if not steps:
        return StepRisk.SAFE
    return max((step.risk for step in steps), key=lambda r: _RISK_ORDER[r])


def topological_sort_steps(steps: Sequence[Step]) -> list[Step]:
    """Order steps respecting depends_on edges and detect missing refs or cycles."""
    by_id: dict[str, Step] = {}
    for step in steps:
        if step.step_id in by_id:
            raise PlanningError(f"Duplicate step_id detected: {step.step_id}")
        by_id[step.step_id] = step

    in_degree: dict[str, int] = {s.step_id: 0 for s in steps}
    dependents: dict[str, list[str]] = {s.step_id: [] for s in steps}

    for step in steps:
        for dep_id in step.depends_on:
            if dep_id not in by_id:
                raise PlanningError(
                    f"Step '{step.step_id}' depends on unknown step '{dep_id}'"
                )
            dependents[dep_id].append(step.step_id)
            in_degree[step.step_id] += 1

    ready: deque[str] = deque(s.step_id for s in steps if in_degree[s.step_id] == 0)
    ordered: list[Step] = []
    while ready:
        current_id = ready.popleft()
        ordered.append(by_id[current_id])
        for child_id in dependents[current_id]:
            in_degree[child_id] -= 1
            if in_degree[child_id] == 0:
                ready.append(child_id)

    if len(ordered) != len(steps):
        raise PlanningError("Cyclic dependency detected in execution plan")
    return ordered


def _plan_file_list(cmd: Command) -> list[Step]:
    return [
        Step(
            tool_name="files",
            action="list",
            params={"path": cmd.arguments.get("path", "."), "recursive": cmd.arguments.get("recursive", False)},
            description="List files in target directory",
            risk=StepRisk.SAFE,
        )
    ]


def _plan_file_move(cmd: Command) -> list[Step]:
    src = cmd.arguments.get("source")
    dst = cmd.arguments.get("destination")
    if not src or not dst:
        raise PlanningError("file.move requires 'source' and 'destination' arguments")
    check = Step(
        tool_name="files",
        action="stat",
        params={"path": src},
        description=f"Verify source exists: {src}",
        risk=StepRisk.SAFE,
    )
    move = Step(
        tool_name="files",
        action="move",
        params={"source": src, "destination": dst},
        description=f"Move {src} to {dst}",
        risk=StepRisk.MODERATE,
        depends_on=[check.step_id],
        reversible=True,
    )
    return [check, move]


def _plan_file_copy(cmd: Command) -> list[Step]:
    src = cmd.arguments.get("source")
    dst = cmd.arguments.get("destination")
    if not src or not dst:
        raise PlanningError("file.copy requires 'source' and 'destination' arguments")
    return [
        Step(
            tool_name="files",
            action="copy",
            params={"source": src, "destination": dst},
            description=f"Copy {src} to {dst}",
            risk=StepRisk.LOW,
            reversible=True,
        )
    ]


def _plan_file_organize(cmd: Command) -> list[Step]:
    directory = cmd.arguments.get("directory", ".")
    strategy = cmd.arguments.get("strategy", "extension")
    preview = Step(
        tool_name="organizer",
        action="plan",
        params={"directory": directory, "strategy": strategy},
        description=f"Preview organization plan for {directory}",
        risk=StepRisk.SAFE,
    )
    apply_step = Step(
        tool_name="organizer",
        action="apply",
        params={"directory": directory, "strategy": strategy},
        description=f"Apply {strategy} organization in {directory}",
        risk=StepRisk.MODERATE,
        depends_on=[preview.step_id],
        reversible=True,
    )
    return [preview, apply_step]


def _plan_file_delete(cmd: Command) -> list[Step]:
    path = cmd.arguments.get("path")
    if not path:
        raise PlanningError("file.delete requires 'path' argument")
    return [
        Step(
            tool_name="files",
            action="delete",
            params={"path": path},
            description=f"Delete {path}",
            risk=StepRisk.DESTRUCTIVE,
        )
    ]


def _plan_clipboard_transform(cmd: Command) -> list[Step]:
    transform = cmd.arguments.get("transform", "trim")
    read = Step(
        tool_name="clipboard",
        action="get",
        params={},
        description="Read current clipboard contents",
        risk=StepRisk.SAFE,
    )
    apply_tx = Step(
        tool_name="clipboard",
        action="transform",
        params={"transform": transform},
        description=f"Apply clipboard transform '{transform}'",
        risk=StepRisk.LOW,
        depends_on=[read.step_id],
        reversible=True,
    )
    return [read, apply_tx]


def _plan_window_layout(cmd: Command) -> list[Step]:
    layout = cmd.arguments.get("layout", "split_horizontal")
    return [
        Step(
            tool_name="windows",
            action="apply_layout",
            params={"layout": layout},
            description=f"Apply window layout '{layout}'",
            risk=StepRisk.LOW,
            reversible=True,
        )
    ]


class ActionPlanner:
    """Compiles Commands into validated, dependency-ordered ExecutionPlans."""

    def __init__(
        self,
        *,
        confirmation_threshold: StepRisk = StepRisk.MODERATE,
        register_defaults: bool = True,
    ) -> None:
        self.confirmation_threshold = confirmation_threshold
        self._builders: dict[str, StepBuilder] = {}
        if register_defaults:
            self.register("file.list", _plan_file_list)
            self.register("file.move", _plan_file_move)
            self.register("file.copy", _plan_file_copy)
            self.register("file.organize", _plan_file_organize)
            self.register("file.delete", _plan_file_delete)
            self.register("clipboard.transform", _plan_clipboard_transform)
            self.register("window.layout", _plan_window_layout)

    def register(self, intent: str, builder: StepBuilder) -> None:
        """Register or replace a step builder for an intent."""
        self._builders[intent] = builder

    def supported_intents(self) -> tuple[str, ...]:
        """Return sorted tuple of intents supported by this planner."""
        return tuple(sorted(self._builders.keys()))

    def plan(self, command: Command) -> ExecutionPlan:
        """Compile a Command into a validated ExecutionPlan."""
        builder = self._builders.get(command.intent)
        if builder is None:
            raise PlanningError(
                f"No planner registered for intent '{command.intent}'",
                context={"intent": command.intent},
            )
        raw_steps = builder(command)
        if not raw_steps:
            raise PlanningError(f"Planner for '{command.intent}' produced zero steps")
        ordered = topological_sort_steps(raw_steps)
        task = Task(
            command=command,
            steps=ordered,
            status=TaskStatus.PLANNING,
            summary=f"{command.intent} ({len(ordered)} step{'s' if len(ordered) != 1 else ''})",
        )
        max_risk = highest_risk(ordered)
        needs_confirm = _RISK_ORDER[max_risk] >= _RISK_ORDER[self.confirmation_threshold]
        return ExecutionPlan(
            task=task,
            execution_order=tuple(s.step_id for s in ordered),
            max_risk=max_risk,
            requires_confirmation=needs_confirm,
        )
