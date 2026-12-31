"""DAG topological sorting and execution engine for DeskPilot workflows."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Callable

from deskpilot.workflows.base import (
    ExecutionContext,
    StepExecutor,
    StepResult,
    StepStatus,
    WorkflowDefinition,
    WorkflowRunResult,
    WorkflowStatus,
    WorkflowStep,
    WorkflowValidationError,
)


class CycleDetectedError(WorkflowValidationError):
    """Raised when a workflow dependency graph contains one or more cycles."""

    def __init__(self, cycle_nodes: list[str]) -> None:
        self.cycle_nodes = list(cycle_nodes)
        joined = ", ".join(self.cycle_nodes)
        super().__init__(f"Cycle detected involving steps: {joined}")


@dataclass(slots=True)
class DAGNode:
    """Internal representation of a workflow step inside a dependency graph."""

    step: WorkflowStep
    dependencies: set[str] = field(default_factory=set)
    dependents: set[str] = field(default_factory=set)
    layer: int = 0


def _build_nodes(workflow: WorkflowDefinition) -> dict[str, DAGNode]:
    """Construct validated DAG nodes and check for unknown step references."""
    nodes: dict[str, DAGNode] = {}
    for step in workflow.steps:
        if step.step_id in nodes:
            raise WorkflowValidationError(f"Duplicate step_id detected: {step.step_id}")
        nodes[step.step_id] = DAGNode(step=step)

    dep_graph = workflow.dependency_graph()
    for target_id, deps in dep_graph.items():
        if target_id not in nodes:
            raise WorkflowValidationError(f"Edge references unknown target step: {target_id}")
        for dep_id in deps:
            if dep_id not in nodes:
                raise WorkflowValidationError(
                    f"Step '{target_id}' depends on unknown step '{dep_id}'"
                )
            nodes[target_id].dependencies.add(dep_id)
            nodes[dep_id].dependents.add(target_id)
    return nodes


def compute_execution_layers(workflow: WorkflowDefinition) -> list[list[str]]:
    """Group step IDs into parallelizable execution layers ordered by dependency."""
    nodes = _build_nodes(workflow)
    if not nodes:
        return []

    indegree: dict[str, int] = {nid: len(node.dependencies) for nid, node in nodes.items()}
    current = sorted(nid for nid, deg in indegree.items() if deg == 0)
    layers: list[list[str]] = []
    visited = 0

    while current:
        layers.append(current)
        next_layer: list[str] = []
        for nid in current:
            visited += 1
            nodes[nid].layer = len(layers) - 1
            for dep_target in sorted(nodes[nid].dependents):
                indegree[dep_target] -= 1
                if indegree[dep_target] == 0:
                    next_layer.append(dep_target)
        current = sorted(next_layer)

    if visited != len(nodes):
        remaining = sorted(nid for nid, deg in indegree.items() if deg > 0)
        raise CycleDetectedError(remaining)
    return layers


def topological_sort(workflow: WorkflowDefinition) -> list[str]:
    """Return a deterministic topological ordering of step IDs in ``workflow``."""
    nodes = _build_nodes(workflow)
    indegree = {nid: len(node.dependencies) for nid, node in nodes.items()}
    ready: deque[str] = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    order: list[str] = []

    while ready:
        nid = ready.popleft()
        order.append(nid)
        for target in sorted(nodes[nid].dependents):
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)

    if len(order) != len(nodes):
        remaining = sorted(nid for nid, deg in indegree.items() if deg > 0)
        raise CycleDetectedError(remaining)
    return order


class DAGEngine:
    """Executes workflow definitions in topological dependency order."""

    def __init__(
        self,
        executor: StepExecutor,
        *,
        fail_fast: bool = True,
        on_step_complete: Callable[[StepResult], None] | None = None,
    ) -> None:
        self._executor = executor
        self._fail_fast = fail_fast
        self._on_step_complete = on_step_complete

    def plan(self, workflow: WorkflowDefinition) -> list[list[WorkflowStep]]:
        """Return ordered execution layers containing concrete ``WorkflowStep`` objects."""
        step_lookup = workflow.step_map()
        layers = compute_execution_layers(workflow)
        return [[step_lookup[sid] for sid in layer] for layer in layers]

    def run(
        self,
        workflow: WorkflowDefinition,
        context: ExecutionContext | None = None,
    ) -> WorkflowRunResult:
        """Execute ``workflow`` topologically and return the aggregate run result."""
        ctx = context or ExecutionContext(
            workflow_id=workflow.workflow_id,
            variables=dict(workflow.variables),
        )
        run_started = datetime.now(timezone.utc)
        order = topological_sort(workflow)
        nodes = _build_nodes(workflow)
        results: dict[str, StepResult] = {}
        aborted = False
        first_error: str | None = None

        for step_id in order:
            step = nodes[step_id].step
            deps_failed = any(
                dep_id in results
                and results[dep_id].status in {StepStatus.FAILED, StepStatus.SKIPPED}
                and not nodes[dep_id].step.continue_on_error
                for dep_id in nodes[step_id].dependencies
            )
            if aborted or deps_failed:
                skipped = StepResult(
                    step_id=step_id,
                    status=StepStatus.SKIPPED,
                    error="Skipped due to upstream failure or abort",
                    finished_at=datetime.now(timezone.utc),
                )
                results[step_id] = skipped
                if self._on_step_complete:
                    self._on_step_complete(skipped)
                continue

            result = self._execute_step(step, ctx)
            results[step_id] = result
            if result.status == StepStatus.SUCCEEDED:
                ctx.set_output(step_id, result.output)
            else:
                if first_error is None:
                    first_error = result.error
                if self._fail_fast and not step.continue_on_error:
                    aborted = True

            if self._on_step_complete:
                self._on_step_complete(result)

        status = self._summarize_status(results, nodes)
        return WorkflowRunResult(
            workflow_id=workflow.workflow_id,
            run_id=ctx.run_id,
            status=status,
            step_results=results,
            started_at=run_started,
            finished_at=datetime.now(timezone.utc),
            error=first_error,
        )

    def _execute_step(self, step: WorkflowStep, context: ExecutionContext) -> StepResult:
        started_at = datetime.now(timezone.utc)
        start_perf = time.perf_counter()
        try:
            output = self._executor.execute(step, context)
            elapsed = (time.perf_counter() - start_perf) * 1000.0
            return StepResult(
                step_id=step.step_id,
                status=StepStatus.SUCCEEDED,
                output=output,
                duration_ms=elapsed,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
            )
        except Exception as exc:
            elapsed = (time.perf_counter() - start_perf) * 1000.0
            return StepResult(
                step_id=step.step_id,
                status=StepStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=elapsed,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
            )

    @staticmethod
    def _summarize_status(
        results: dict[str, StepResult],
        nodes: dict[str, DAGNode],
    ) -> WorkflowStatus:
        if not results:
            return WorkflowStatus.SUCCEEDED
        hard_failures = [
            sid
            for sid, res in results.items()
            if res.status == StepStatus.FAILED and not nodes[sid].step.continue_on_error
        ]
        soft_failures = [
            sid
            for sid, res in results.items()
            if res.status == StepStatus.FAILED and nodes[sid].step.continue_on_error
        ]
        if hard_failures:
            return WorkflowStatus.FAILED
        if soft_failures:
            return WorkflowStatus.PARTIAL
        return WorkflowStatus.SUCCEEDED
