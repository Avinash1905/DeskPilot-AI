"""Declarative conditional branching and loop control-flow nodes for workflows."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Callable

from deskpilot.workflows.base import ExecutionContext, WorkflowExecutionError


class ComparisonOp(str, Enum):
    """Safe comparison operators supported by ``ConditionExpr``."""

    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    CONTAINS = "contains"
    IN = "in"
    MATCHES = "matches"
    EXISTS = "exists"
    TRUTHY = "truthy"


def _resolve_field(field_path: str, data: dict[str, Any]) -> tuple[bool, Any]:
    current: Any = data
    for part in field_path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif hasattr(current, part) and not part.startswith("_"):
            current = getattr(current, part)
        else:
            return False, None
    return True, current


@dataclass(frozen=True, slots=True)
class ConditionExpr:
    """Leaf comparison predicate evaluated against a context mapping."""

    field: str
    op: ComparisonOp
    expected: Any = None
    negate: bool = False


class ConditionEvaluator:
    """Evaluates ``ConditionExpr`` predicates and logical combinations."""

    def evaluate(self, condition: ConditionExpr, context: dict[str, Any]) -> bool:
        """Evaluate ``condition`` against ``context``."""
        exists, actual = _resolve_field(condition.field, context)
        result = self._apply(condition.op, exists, actual, condition.expected)
        return (not result) if condition.negate else result

    def evaluate_all(self, conditions: list[ConditionExpr], context: dict[str, Any]) -> bool:
        """Return True when every predicate evaluates to True."""
        return all(self.evaluate(cond, context) for cond in conditions)

    def evaluate_any(self, conditions: list[ConditionExpr], context: dict[str, Any]) -> bool:
        """Return True when at least one predicate evaluates to True."""
        return any(self.evaluate(cond, context) for cond in conditions)

    @staticmethod
    def _apply(op: ComparisonOp, exists: bool, actual: Any, expected: Any) -> bool:
        if op == ComparisonOp.EXISTS:
            return exists and actual is not None
        if op == ComparisonOp.TRUTHY:
            return bool(actual) if exists else False
        if not exists:
            return False
        if op == ComparisonOp.EQ:
            return bool(actual == expected)
        if op == ComparisonOp.NE:
            return bool(actual != expected)
        if op == ComparisonOp.GT:
            return bool(actual > expected)
        if op == ComparisonOp.GTE:
            return bool(actual >= expected)
        if op == ComparisonOp.LT:
            return bool(actual < expected)
        if op == ComparisonOp.LTE:
            return bool(actual <= expected)
        if op == ComparisonOp.CONTAINS:
            return expected in actual if actual is not None else False
        if op == ComparisonOp.IN:
            return actual in expected if expected is not None else False
        if op == ComparisonOp.MATCHES:
            return re.search(str(expected), str(actual)) is not None
        raise WorkflowExecutionError(f"Unsupported comparison operator: {op}")


@dataclass(slots=True)
class BranchNode:
    """Routes execution to a target step list based on predicate evaluation."""

    node_id: str
    conditions: list[ConditionExpr]
    on_true: list[str]
    on_false: list[str] = field(default_factory=list)
    match_mode: str = "all"

    def select_branch(self, context: ExecutionContext) -> list[str]:
        """Return the ordered step IDs for the selected branch."""
        evaluator = ConditionEvaluator()
        scope = {**context.variables, **context.step_outputs}
        if self.match_mode == "any":
            passed = evaluator.evaluate_any(self.conditions, scope)
        else:
            passed = evaluator.evaluate_all(self.conditions, scope)
        return list(self.on_true if passed else self.on_false)


@dataclass(slots=True)
class LoopNode:
    """Bounded iteration node supporting both for-each and while-condition loops."""

    node_id: str
    items_key: str | None = None
    item_var: str = "item"
    index_var: str = "index"
    while_conditions: list[ConditionExpr] = field(default_factory=list)
    max_iterations: int = 100
    break_on_error: bool = True


@dataclass(slots=True)
class LoopResult:
    """Aggregated outcome emitted after running a ``LoopNode``."""

    node_id: str
    iterations: int
    outputs: list[Any]
    terminated_early: bool = False
    error: str | None = None


class ControlFlowRunner:
    """Executes branch selections and bounded loops against an ``ExecutionContext``."""

    def __init__(self, evaluator: ConditionEvaluator | None = None) -> None:
        self._evaluator = evaluator or ConditionEvaluator()

    def run_branch(self, node: BranchNode, context: ExecutionContext) -> list[str]:
        """Select the branch target IDs for ``node`` under ``context``."""
        return node.select_branch(context)

    def run_loop(
        self,
        node: LoopNode,
        context: ExecutionContext,
        body: Callable[[ExecutionContext, int, Any], Any],
    ) -> LoopResult:
        """Iterate ``body`` over items or while conditions up to ``max_iterations``."""
        if node.max_iterations <= 0:
            raise WorkflowExecutionError("Loop max_iterations must be positive")

        outputs: list[Any] = []
        terminated_early = False
        error: str | None = None

        if node.items_key is not None:
            raw_items = context.get_value(node.items_key, [])
            if not isinstance(raw_items, (list, tuple)):
                raise WorkflowExecutionError(
                    f"Loop items key '{node.items_key}' did not resolve to a sequence"
                )
            for idx, item in enumerate(raw_items):
                if idx >= node.max_iterations:
                    terminated_early = True
                    break
                context.variables[node.item_var] = item
                context.variables[node.index_var] = idx
                try:
                    outputs.append(body(context, idx, item))
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    if node.break_on_error:
                        terminated_early = True
                        break
            return LoopResult(
                node_id=node.node_id,
                iterations=len(outputs),
                outputs=outputs,
                terminated_early=terminated_early,
                error=error,
            )

        idx = 0
        while idx < node.max_iterations:
            scope = {**context.variables, **context.step_outputs}
            if node.while_conditions and not self._evaluator.evaluate_all(
                node.while_conditions, scope
            ):
                break
            context.variables[node.index_var] = idx
            try:
                outputs.append(body(context, idx, None))
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                if node.break_on_error:
                    terminated_early = True
                    break
            idx += 1
        else:
            terminated_early = True

        return LoopResult(
            node_id=node.node_id,
            iterations=len(outputs),
            outputs=outputs,
            terminated_early=terminated_early,
            error=error,
        )
