"""Evaluation metrics and benchmark harness for DeskPilot-AI agents."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Sequence


class MatchMode(str, Enum):
    """Supported scoring strategies for EvalCase assertions."""

    EXACT = "exact"
    CONTAINS = "contains"
    REGEX = "regex"


@dataclass(frozen=True)
class EvalCase:
    """Single benchmark test case executed against an agent runner."""

    case_id: str
    prompt: str
    expected: str
    match_mode: MatchMode = MatchMode.CONTAINS
    max_steps: int | None = None
    tags: tuple[str, ...] = ()
    custom_scorer: Callable[[str], float] | None = None


@dataclass(frozen=True)
class CaseResult:
    """Evaluation outcome recorded for one EvalCase."""

    case_id: str
    passed: bool
    score: float
    output: str
    expected: str
    steps_taken: int
    latency_ms: float
    error: str | None = None


@dataclass(frozen=True)
class BenchmarkReport:
    """Aggregated summary across an entire benchmark suite."""

    suite_name: str
    total_cases: int
    passed_cases: int
    pass_rate: float
    mean_score: float
    avg_steps: float
    mean_latency_ms: float
    p95_latency_ms: float
    results: tuple[CaseResult, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize report metrics and case results to JSON-ready dict."""
        return asdict(self)

    def to_markdown(self) -> str:
        """Render a concise markdown benchmark summary table."""
        lines = [
            f"# Benchmark Report: {self.suite_name}",
            "",
            f"- **Pass Rate:** {self.pass_rate * 100:.1f}% ({self.passed_cases}/{self.total_cases})",
            f"- **Mean Score:** {self.mean_score:.3f}",
            f"- **Avg Steps:** {self.avg_steps:.2f}",
            f"- **Latency (mean / p95):** {self.mean_latency_ms:.1f} ms / {self.p95_latency_ms:.1f} ms",
            "",
            "| Case | Passed | Score | Steps | Latency (ms) | Error |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for res in self.results:
            flag = "PASS" if res.passed else "FAIL"
            err = res.error or ""
            lines.append(
                f"| {res.case_id} | {flag} | {res.score:.2f} | {res.steps_taken} | {res.latency_ms:.1f} | {err} |"
            )
        return "\n".join(lines) + "\n"

    def save_json(self, path: Path) -> Path:
        """Write benchmark report JSON to disk."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return path


def score_output(case: EvalCase, output: str) -> float:
    """Compute a normalized score in [0.0, 1.0] for an agent output."""
    if case.custom_scorer is not None:
        return max(0.0, min(1.0, float(case.custom_scorer(output))))
    if case.match_mode == MatchMode.EXACT:
        return 1.0 if output.strip() == case.expected.strip() else 0.0
    if case.match_mode == MatchMode.CONTAINS:
        return 1.0 if case.expected.lower() in output.lower() else 0.0
    if case.match_mode == MatchMode.REGEX:
        return 1.0 if re.search(case.expected, output, re.IGNORECASE) else 0.0
    raise ValueError(f"Unsupported match_mode: {case.match_mode}")


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


# Runner returns (output_text, steps_taken)
AgentRunner = Callable[[str], tuple[str, int]]


class BenchmarkHarness:
    """Executes EvalCase suites against an agent runner and aggregates metrics."""

    def __init__(self, runner: AgentRunner, *, pass_threshold: float = 1.0) -> None:
        if not (0.0 < pass_threshold <= 1.0):
            raise ValueError("pass_threshold must be in (0, 1].")
        self._runner = runner
        self._pass_threshold = pass_threshold

    def run_suite(
        self,
        cases: Sequence[EvalCase],
        *,
        suite_name: str = "deskpilot-eval",
        tag: str | None = None,
    ) -> BenchmarkReport:
        """Run all matching cases and return an aggregated BenchmarkReport."""
        selected = [
            c for c in cases if tag is None or tag.strip().lower() in {t.lower() for t in c.tags}
        ]
        results: list[CaseResult] = []
        for case in selected:
            results.append(self._run_case(case))

        total = len(results)
        passed = sum(1 for r in results if r.passed)
        latencies = [r.latency_ms for r in results]
        return BenchmarkReport(
            suite_name=suite_name,
            total_cases=total,
            passed_cases=passed,
            pass_rate=round(passed / total, 4) if total else 0.0,
            mean_score=round(sum(r.score for r in results) / total, 4) if total else 0.0,
            avg_steps=round(sum(r.steps_taken for r in results) / total, 2) if total else 0.0,
            mean_latency_ms=round(sum(latencies) / total, 2) if total else 0.0,
            p95_latency_ms=_percentile(latencies, 95.0),
            results=tuple(results),
        )

    def _run_case(self, case: EvalCase) -> CaseResult:
        start = time.monotonic()
        try:
            output, steps = self._runner(case.prompt)
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
            score = round(score_output(case, output), 4)
            step_ok = case.max_steps is None or steps <= case.max_steps
            error = None if step_ok else f"Exceeded max_steps ({steps} > {case.max_steps})"
            return CaseResult(
                case_id=case.case_id,
                passed=bool(score >= self._pass_threshold and step_ok),
                score=score,
                output=output,
                expected=case.expected,
                steps_taken=int(steps),
                latency_ms=latency_ms,
                error=error,
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
            return CaseResult(
                case_id=case.case_id,
                passed=False,
                score=0.0,
                output="",
                expected=case.expected,
                steps_taken=0,
                latency_ms=latency_ms,
                error=f"{type(exc).__name__}: {exc}",
            )
