"""ReAct (Reason-Act-Observe) execution loop for DeskPilot-AI."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

_THOUGHT_RE = re.compile(r"Thought:\s*(.+?)(?=\n(?:Action|Final Answer):|\Z)", re.DOTALL | re.IGNORECASE)
_ACTION_RE = re.compile(r"Action:\s*([a-zA-Z0-9_.-]+)", re.IGNORECASE)
_INPUT_RE = re.compile(r"Action Input:\s*(.+?)(?=\n(?:Thought|Observation|Final Answer):|\Z)", re.DOTALL | re.IGNORECASE)
_FINAL_RE = re.compile(r"Final Answer:\s*(.+)", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ParsedDecision:
    """Structured decision parsed from a planner response."""

    thought: str
    action: str | None = None
    action_input: dict[str, Any] = field(default_factory=dict)
    final_answer: str | None = None

    @property
    def is_final(self) -> bool:
        """Return True when the planner produced a final answer."""
        return self.final_answer is not None


@dataclass(frozen=True)
class ReActStep:
    """Single Thought-Action-Observation trace record."""

    step_index: int
    thought: str
    action: str | None = None
    action_input: dict[str, Any] = field(default_factory=dict)
    observation: str = ""
    is_error: bool = False
    duration_ms: float = 0.0


@dataclass(frozen=True)
class ReActOutcome:
    """Complete result of a ReActExecutor run."""

    goal: str
    answer: str
    completed: bool
    steps: tuple[ReActStep, ...]
    stop_reason: str
    elapsed_seconds: float

    def to_trace_dict(self) -> dict[str, Any]:
        """Serialize the run trace to a JSON-compatible dict."""
        return {
            "goal": self.goal,
            "answer": self.answer,
            "completed": self.completed,
            "stop_reason": self.stop_reason,
            "elapsed_seconds": self.elapsed_seconds,
            "steps": [asdict(step) for step in self.steps],
        }


PlannerCallable = Callable[[str, list[ReActStep]], str | Mapping[str, Any]]
ToolCallable = Callable[[str, dict[str, Any]], str]
StepHook = Callable[[ReActStep], None]


def parse_react_output(raw: str | Mapping[str, Any]) -> ParsedDecision:
    """Parse either a dict/JSON payload or canonical ReAct text format."""
    if isinstance(raw, Mapping):
        return _decision_from_mapping(raw)
    text = raw.strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                return _decision_from_mapping(payload)
        except json.JSONDecodeError:
            pass

    thought_match = _THOUGHT_RE.search(text)
    thought = thought_match.group(1).strip() if thought_match else ""
    final_match = _FINAL_RE.search(text)
    if final_match:
        return ParsedDecision(thought=thought, final_answer=final_match.group(1).strip())

    action_match = _ACTION_RE.search(text)
    if not action_match:
        return ParsedDecision(thought=thought, final_answer=text)

    action_name = action_match.group(1).strip()
    input_match = _INPUT_RE.search(text)
    args: dict[str, Any] = {}
    if input_match:
        raw_input = input_match.group(1).strip()
        if raw_input:
            try:
                parsed_args = json.loads(raw_input)
                args = parsed_args if isinstance(parsed_args, dict) else {"value": parsed_args}
            except json.JSONDecodeError:
                args = {"input": raw_input}
    return ParsedDecision(thought=thought, action=action_name, action_input=args)


def _decision_from_mapping(data: Mapping[str, Any]) -> ParsedDecision:
    thought = str(data.get("thought", "")).strip()
    if "final_answer" in data and data["final_answer"] is not None:
        return ParsedDecision(thought=thought, final_answer=str(data["final_answer"]))
    action = data.get("action")
    raw_args = data.get("action_input", {})
    args = dict(raw_args) if isinstance(raw_args, Mapping) else {"input": raw_args}
    return ParsedDecision(
        thought=thought,
        action=str(action).strip() if action else None,
        action_input=args,
    )


class ReActExecutor:
    """Runs a bounded Thought -> Action -> Observation loop."""

    def __init__(
        self,
        planner: PlannerCallable,
        tool_runner: ToolCallable,
        *,
        max_steps: int = 10,
        max_consecutive_errors: int = 3,
        on_step: StepHook | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1.")
        if max_consecutive_errors < 1:
            raise ValueError("max_consecutive_errors must be >= 1.")
        self._planner = planner
        self._tool_runner = tool_runner
        self._max_steps = max_steps
        self._max_errors = max_consecutive_errors
        self._on_step = on_step

    def run(self, goal: str) -> ReActOutcome:
        """Execute the ReAct loop for the provided user goal."""
        if not goal.strip():
            raise ValueError("Goal must not be empty.")
        start_time = time.monotonic()
        trace: list[ReActStep] = []
        consecutive_errors = 0

        for step_index in range(1, self._max_steps + 1):
            step_start = time.monotonic()
            raw_decision = self._planner(goal, list(trace))
            decision = parse_react_output(raw_decision)

            if decision.is_final:
                duration_ms = round((time.monotonic() - step_start) * 1000.0, 2)
                step = ReActStep(
                    step_index=step_index,
                    thought=decision.thought,
                    duration_ms=duration_ms,
                )
                trace.append(step)
                self._emit(step)
                return ReActOutcome(
                    goal=goal,
                    answer=decision.final_answer or "",
                    completed=True,
                    steps=tuple(trace),
                    stop_reason="final_answer",
                    elapsed_seconds=round(time.monotonic() - start_time, 4),
                )

            if not decision.action:
                observation = "Error: planner returned neither an action nor a final answer."
                is_error = True
            else:
                try:
                    observation = str(self._tool_runner(decision.action, decision.action_input))
                    is_error = False
                except Exception as exc:
                    observation = f"ToolError({decision.action}): {exc}"
                    is_error = True

            consecutive_errors = consecutive_errors + 1 if is_error else 0
            duration_ms = round((time.monotonic() - step_start) * 1000.0, 2)
            step = ReActStep(
                step_index=step_index,
                thought=decision.thought,
                action=decision.action,
                action_input=decision.action_input,
                observation=observation,
                is_error=is_error,
                duration_ms=duration_ms,
            )
            trace.append(step)
            self._emit(step)

            if consecutive_errors >= self._max_errors:
                return ReActOutcome(
                    goal=goal,
                    answer="",
                    completed=False,
                    steps=tuple(trace),
                    stop_reason="max_consecutive_errors",
                    elapsed_seconds=round(time.monotonic() - start_time, 4),
                )

        return ReActOutcome(
            goal=goal,
            answer="",
            completed=False,
            steps=tuple(trace),
            stop_reason="max_steps",
            elapsed_seconds=round(time.monotonic() - start_time, 4),
        )

    def _emit(self, step: ReActStep) -> None:
        if self._on_step is not None:
            self._on_step(step)
