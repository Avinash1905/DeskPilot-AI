"""Parallel thread-pool executor for running independent workflow DAG layers."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
import threading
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
)
from deskpilot.workflows.dag import compute_execution_layers


@dataclass(frozen=True, slots=True)
class PoolConfig:
    """Concurrency and timeout configuration for ``StepExecutorPool``."""

    max_workers: int = 4
    default_timeout_seconds: float = 60.0
    fail_fast: bool = True
    thread_name_prefix: str = "deskpilot-step"

    def __post_init__(self) -> None:
        if self.max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if self.default_timeout_seconds <= 0:
            raise ValueError("default_timeout_seconds must be > 0")


@dataclass(frozen=True, slots=True)
class PoolStats:
    """Runtime execution statistics collected by ``StepExecutorPool``."""

    submitted: int
    succeeded: int
    failed: int
    timed_out: int
    total_duration_ms: float


class StepExecutorPool:
    """Runs independent workflow steps in parallel using a bounded thread pool."""

    def __init__(
        self,
        executor: StepExecutor,
        config: PoolConfig | None = None,
        *,
        on_step_complete: Callable[[StepResult], None] | None = None,
    ) -> None:
        self._executor = executor
        self._config = config or PoolConfig()
        self._on_step_complete = on_step_complete
        self._lock = threading.Lock()
        self._submitted = 0
        self._succeeded = 0
        self._failed = 0
        self._timed_out = 0
        self._total_duration_ms = 0.0

    def stats(self) -> PoolStats:
        """Return a thread-safe snapshot of cumulative pool statistics."""
        with self._lock:
            return PoolStats(
                submitted=self._submitted,
                succeeded=self._succeeded,
                failed=self._failed,
                timed_out=self._timed_out,
                total_duration_ms=self._total_duration_ms,
            )

    def run_layer(self, steps: list[WorkflowStep], context: ExecutionContext) -> dict[str, StepResult]:
        """Execute a batch of independent steps concurrently and return their results."""
        if not steps:
            return {}

        results: dict[str, StepResult] = {}
        with ThreadPoolExecutor(
            max_workers=min(self._config.max_workers, len(steps)),
            thread_name_prefix=self._config.thread_name_prefix,
        ) as pool:
            future_map: dict[Future[StepResult], WorkflowStep] = {}
            deadlines: dict[Future[StepResult], float] = {}
            now = time.monotonic()

            for step in steps:
                fut = pool.submit(self._run_single, step, context)
                future_map[fut] = step
                timeout = step.timeout_seconds or self._config.default_timeout_seconds
                deadlines[fut] = now + timeout
                with self._lock:
                    self._submitted += 1

            pending = set(future_map.keys())
            while pending:
                soonest = min(deadlines[f] for f in pending)
                wait_slice = max(0.01, soonest - time.monotonic())
                done, pending = wait(pending, timeout=wait_slice, return_when=FIRST_COMPLETED)

                for fut in done:
                    step = future_map[fut]
                    result = fut.result()
                    results[step.step_id] = result
                    self._record_result(step, result, context)

                current = time.monotonic()
                expired = [f for f in pending if current >= deadlines[f]]
                for fut in expired:
                    pending.remove(fut)
                    fut.cancel()
                    step = future_map[fut]
                    timed = StepResult(
                        step_id=step.step_id,
                        status=StepStatus.FAILED,
                        error=f"TimeoutError: step exceeded {step.timeout_seconds}s",
                        finished_at=datetime.now(timezone.utc),
                    )
                    with self._lock:
                        self._timed_out += 1
                    results[step.step_id] = timed
                    self._record_result(step, timed, context)
        return results

    def run_workflow(
        self,
        workflow: WorkflowDefinition,
        context: ExecutionContext | None = None,
    ) -> WorkflowRunResult:
        """Execute every DAG layer of ``workflow``, parallelizing steps within each layer."""
        ctx = context or ExecutionContext(
            workflow_id=workflow.workflow_id,
            variables=dict(workflow.variables),
        )
        started_at = datetime.now(timezone.utc)
        step_lookup = workflow.step_map()
        layers = compute_execution_layers(workflow)
        all_results: dict[str, StepResult] = {}
        first_error: str | None = None
        aborted = False

        for layer_ids in layers:
            layer_steps = [step_lookup[sid] for sid in layer_ids]
            if aborted:
                for step in layer_steps:
                    skipped = StepResult(
                        step_id=step.step_id,
                        status=StepStatus.SKIPPED,
                        error="Skipped due to earlier layer failure",
                        finished_at=datetime.now(timezone.utc),
                    )
                    all_results[step.step_id] = skipped
                continue

            layer_results = self.run_layer(layer_steps, ctx)
            all_results.update(layer_results)
            for step in layer_steps:
                res = layer_results[step.step_id]
                if res.status == StepStatus.FAILED and not step.continue_on_error:
                    if first_error is None:
                        first_error = res.error
                    if self._config.fail_fast:
                        aborted = True

        hard_fail = any(
            res.status == StepStatus.FAILED and not step_lookup[sid].continue_on_error
            for sid, res in all_results.items()
        )
        soft_fail = any(
            res.status == StepStatus.FAILED and step_lookup[sid].continue_on_error
            for sid, res in all_results.items()
        )
        status = (
            WorkflowStatus.FAILED
            if hard_fail
            else WorkflowStatus.PARTIAL
            if soft_fail
            else WorkflowStatus.SUCCEEDED
        )
        return WorkflowRunResult(
            workflow_id=workflow.workflow_id,
            run_id=ctx.run_id,
            status=status,
            step_results=all_results,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
            error=first_error,
        )

    def _run_single(self, step: WorkflowStep, context: ExecutionContext) -> StepResult:
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        try:
            output = self._executor.execute(step, context)
            elapsed = (time.perf_counter() - t0) * 1000.0
            return StepResult(
                step_id=step.step_id,
                status=StepStatus.SUCCEEDED,
                output=output,
                duration_ms=elapsed,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
            )
        except Exception as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return StepResult(
                step_id=step.step_id,
                status=StepStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=elapsed,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
            )

    def _record_result(
        self,
        step: WorkflowStep,
        result: StepResult,
        context: ExecutionContext,
    ) -> None:
        with self._lock:
            self._total_duration_ms += result.duration_ms
            if result.status == StepStatus.SUCCEEDED:
                self._succeeded += 1
                context.set_output(step.step_id, result.output)
            else:
                self._failed += 1
        if self._on_step_complete is not None:
            self._on_step_complete(result)
