"""Risk-level classifier scoring pending DeskPilot actions."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from deskpilot.safety.base import (
    ActionCategory,
    ActionRequest,
    PermissionEffect,
    PolicyDecision,
    RiskLevel,
    SafetyGuard,
)

_CATEGORY_BASE_SCORES: dict[ActionCategory, int] = {
    ActionCategory.CLIPBOARD: 10,
    ActionCategory.APPLICATION: 15,
    ActionCategory.WORKFLOW: 15,
    ActionCategory.FILESYSTEM: 20,
    ActionCategory.NETWORK: 25,
    ActionCategory.SHELL: 40,
    ActionCategory.SYSTEM: 45,
}

_SENSITIVE_TARGET_RE = re.compile(
    r"(/etc/|/bin/|/usr/bin/|c:\\windows|\.ssh|\.env|id_rsa|credentials|keychain)",
    re.IGNORECASE,
)
_DESTRUCTIVE_ACTION_RE = re.compile(
    r"(delete|remove|rmdir|purge|wipe|format|drop|truncate|kill|shutdown|reboot|chmod|chown|sudo)",
    re.IGNORECASE,
)
_READ_ONLY_ACTION_RE = re.compile(
    r"(list|read|get|view|stat|status|diff|log|search|check|preview)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class RiskFactor:
    """Single weighted contributor to an action's total risk score."""

    name: str
    points: int
    reason: str


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    """Complete risk classification produced by ``RiskScorer.assess``."""

    score: int
    level: RiskLevel
    factors: tuple[RiskFactor, ...] = field(default_factory=tuple)

    @property
    def summary(self) -> str:
        """Return a concise explanation of the score and contributing factors."""
        details = ", ".join(f"{f.name}({f.points:+d})" for f in self.factors)
        return f"{self.level.value.upper()} risk (score={self.score}): {details}"


def score_to_level(score: int) -> RiskLevel:
    """Map a normalized integer score [0, 100] to a ``RiskLevel`` bucket."""
    if score >= 75:
        return RiskLevel.CRITICAL
    if score >= 50:
        return RiskLevel.HIGH
    if score >= 25:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


class RiskScorer(SafetyGuard):
    """Heuristic risk classifier assigning scores and gating thresholds to actions."""

    def __init__(
        self,
        *,
        approval_threshold: RiskLevel = RiskLevel.HIGH,
        deny_threshold: RiskLevel | None = None,
    ) -> None:
        self._approval_threshold = approval_threshold
        self._deny_threshold = deny_threshold

    def assess(self, request: ActionRequest) -> RiskAssessment:
        """Evaluate ``request`` and return its clamped risk score, level, and factors."""
        factors: list[RiskFactor] = []
        base = _CATEGORY_BASE_SCORES.get(request.category, 20)
        factors.append(
            RiskFactor("category_base", base, f"Base risk for {request.category.value}")
        )

        if _DESTRUCTIVE_ACTION_RE.search(request.action):
            factors.append(
                RiskFactor("destructive_action", 35, f"Action '{request.action}' appears destructive")
            )
        elif _READ_ONLY_ACTION_RE.search(request.action):
            factors.append(
                RiskFactor("read_only_action", -10, f"Action '{request.action}' appears read-only")
            )

        target_text = f"{request.target} {request.params.get('path', '')} {request.params.get('command', '')}"
        if _SENSITIVE_TARGET_RE.search(target_text):
            factors.append(
                RiskFactor("sensitive_target", 35, "References a sensitive system or secret path")
            )

        if request.params.get("recursive") is True:
            factors.append(RiskFactor("recursive_flag", 15, "Operation requested recursively"))
        if request.params.get("force") is True:
            factors.append(RiskFactor("force_flag", 15, "Force flag bypasses standard safeguards"))
        if request.params.get("elevated") is True or request.params.get("sudo") is True:
            factors.append(RiskFactor("privilege_escalation", 30, "Requests elevated privileges"))

        items = request.params.get("items") or request.params.get("paths")
        if isinstance(items, (list, tuple)) and len(items) >= 20:
            factors.append(
                RiskFactor("bulk_scope", 20, f"Affects {len(items)} items in a single request")
            )

        total = max(0, min(100, sum(f.points for f in factors)))
        return RiskAssessment(score=total, level=score_to_level(total), factors=tuple(factors))

    def check(self, request: ActionRequest) -> PolicyDecision:
        """Convert the computed ``RiskAssessment`` into a ``PolicyDecision``."""
        assessment = self.assess(request)
        order = {
            RiskLevel.LOW: 0,
            RiskLevel.MEDIUM: 1,
            RiskLevel.HIGH: 2,
            RiskLevel.CRITICAL: 3,
        }
        if (
            self._deny_threshold is not None
            and order[assessment.level] >= order[self._deny_threshold]
        ):
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason=assessment.summary,
                risk_level=assessment.level,
            )
        if order[assessment.level] >= order[self._approval_threshold]:
            return PolicyDecision(
                effect=PermissionEffect.REQUIRE_APPROVAL,
                reason=assessment.summary,
                risk_level=assessment.level,
            )
        return PolicyDecision(
            effect=PermissionEffect.ALLOW,
            reason=assessment.summary,
            risk_level=assessment.level,
        )
