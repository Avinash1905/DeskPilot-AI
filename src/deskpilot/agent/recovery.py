"""Loop detection and escalating recovery strategies for DeskPilot-AI agents."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class LoopKind(str, Enum):
    """Categories of non-progressing execution loops."""

    EXACT_REPEAT = "exact_repeat"
    ALTERNATING_CYCLE = "alternating_cycle"
    REPEATED_ERROR = "repeated_error"


class RecoveryAction(str, Enum):
    """Remediation steps suggested when a loop is detected."""

    REPLAN_WITH_HINT = "replan_with_hint"
    SWITCH_TOOL = "switch_tool"
    ASK_USER = "ask_user"
    ABORT = "abort"


@dataclass(frozen=True)
class ActionEvent:
    """Normalized summary of one executed agent step."""

    action: str
    arguments: dict[str, Any]
    observation: str = ""
    is_error: bool = False

    def signature(self) -> str:
        """Compute a deterministic hash representing action + arguments."""
        canonical = json.dumps(
            {"action": self.action, "arguments": self.arguments},
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def error_signature(self) -> str:
        """Compute a normalized signature for an error observation."""
        normalized = " ".join(self.observation.lower().split())[:120]
        return f"{self.action}:{normalized}"


@dataclass(frozen=True)
class LoopDetection:
    """Diagnostic report describing a detected execution loop."""

    kind: LoopKind
    occurrences: int
    detail: str
    involved_actions: tuple[str, ...]


@dataclass(frozen=True)
class RecoveryPlan:
    """Actionable recovery directive issued by RecoveryStrategy."""

    action: RecoveryAction
    hint: str
    detection: LoopDetection
    attempt: int


class LoopDetector:
    """Sliding-window detector for stuck or oscillating agent loops."""

    def __init__(
        self,
        *,
        repeat_threshold: int = 3,
        error_threshold: int = 3,
        window_size: int = 12,
    ) -> None:
        if repeat_threshold < 2 or error_threshold < 2:
            raise ValueError("Thresholds must be >= 2.")
        self._repeat_threshold = repeat_threshold
        self._error_threshold = error_threshold
        self._window_size = max(4, window_size)
        self._events: list[ActionEvent] = []

    def record(
        self,
        action: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        observation: str = "",
        is_error: bool = False,
    ) -> LoopDetection | None:
        """Append an event and return a LoopDetection if a loop is present."""
        event = ActionEvent(
            action=action,
            arguments=dict(arguments or {}),
            observation=observation,
            is_error=is_error,
        )
        self._events.append(event)
        if len(self._events) > self._window_size:
            del self._events[: len(self._events) - self._window_size]
        return self.inspect()

    def inspect(self) -> LoopDetection | None:
        """Analyze recent events for exact repeats, A-B cycles, or repeated errors."""
        if len(self._events) < 2:
            return None

        last_sig = self._events[-1].signature()
        exact_count = 0
        for ev in reversed(self._events):
            if ev.signature() == last_sig:
                exact_count += 1
            else:
                break
        if exact_count >= self._repeat_threshold:
            act = self._events[-1].action
            return LoopDetection(
                kind=LoopKind.EXACT_REPEAT,
                occurrences=exact_count,
                detail=f"Action '{act}' repeated {exact_count} times with identical arguments.",
                involved_actions=(act,),
            )

        if len(self._events) >= 4:
            a1, b1, a2, b2 = self._events[-4:]
            if a1.signature() == a2.signature() and b1.signature() == b2.signature() and a1.signature() != b1.signature():
                return LoopDetection(
                    kind=LoopKind.ALTERNATING_CYCLE,
                    occurrences=2,
                    detail=f"Alternating cycle detected between '{a1.action}' and '{b1.action}'.",
                    involved_actions=(a1.action, b1.action),
                )

        if self._events[-1].is_error:
            err_sig = self._events[-1].error_signature()
            err_count = sum(1 for ev in self._events if ev.is_error and ev.error_signature() == err_sig)
            if err_count >= self._error_threshold:
                act = self._events[-1].action
                return LoopDetection(
                    kind=LoopKind.REPEATED_ERROR,
                    occurrences=err_count,
                    detail=f"Action '{act}' hit the same error {err_count} times.",
                    involved_actions=(act,),
                )
        return None

    def reset(self) -> None:
        """Clear recorded history."""
        self._events.clear()


class RecoveryStrategy:
    """Escalates recovery guidance across consecutive loop detections."""

    def __init__(self, *, max_attempts: int = 3) -> None:
        self._max_attempts = max(1, max_attempts)
        self._attempts = 0

    def plan(self, detection: LoopDetection) -> RecoveryPlan:
        """Produce the next escalating RecoveryPlan for a detected loop."""
        self._attempts += 1
        involved = ", ".join(detection.involved_actions)
        if self._attempts == 1:
            return RecoveryPlan(
                action=RecoveryAction.REPLAN_WITH_HINT,
                hint=f"Avoid repeating [{involved}]. Re-evaluate observations and try a different argument or plan.",
                detection=detection,
                attempt=self._attempts,
            )
        if self._attempts == 2:
            return RecoveryPlan(
                action=RecoveryAction.SWITCH_TOOL,
                hint=f"Loop persists for [{involved}]. Select an alternative tool or verify preconditions first.",
                detection=detection,
                attempt=self._attempts,
            )
        if self._attempts < self._max_attempts:
            return RecoveryPlan(
                action=RecoveryAction.ASK_USER,
                hint=f"Unable to break loop ({detection.detail}). Ask the user for clarification or manual input.",
                detection=detection,
                attempt=self._attempts,
            )
        return RecoveryPlan(
            action=RecoveryAction.ABORT,
            hint=f"Aborting run after {self._attempts} failed recovery attempts: {detection.detail}",
            detection=detection,
            attempt=self._attempts,
        )

    def reset(self) -> None:
        """Reset escalation counter after measurable progress."""
        self._attempts = 0
