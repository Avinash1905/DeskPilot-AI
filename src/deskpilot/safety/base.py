"""Core permission policy schema, risk classifications, and safety guard base."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import fnmatch
from typing import Any


class SafetyError(Exception):
    """Base exception raised by DeskPilot safety guards and policies."""


class PolicyDeniedError(SafetyError):
    """Raised when an action is rejected by an active safety policy."""

    def __init__(self, decision: PolicyDecision) -> None:
        self.decision = decision
        super().__init__(decision.reason)


class PermissionEffect(str, Enum):
    """Decision outcomes produced by permission policy evaluation."""

    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class RiskLevel(str, Enum):
    """Qualitative risk severity levels assigned to desktop actions."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ActionCategory(str, Enum):
    """Functional domains used for scoping safety rules."""

    FILESYSTEM = "filesystem"
    SHELL = "shell"
    NETWORK = "network"
    APPLICATION = "application"
    CLIPBOARD = "clipboard"
    SYSTEM = "system"
    WORKFLOW = "workflow"


@dataclass(frozen=True, slots=True)
class ActionRequest:
    """Normalized description of a pending action awaiting safety evaluation."""

    action: str
    category: ActionCategory
    actor: str = "agent"
    target: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    workspace: str = "default"
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class PolicyRule:
    """Declarative rule granting, denying, or gating matching ``ActionRequest`` objects."""

    rule_id: str
    effect: PermissionEffect
    action_pattern: str = "*"
    categories: frozenset[ActionCategory] = field(default_factory=frozenset)
    target_pattern: str = "*"
    workspaces: frozenset[str] = field(default_factory=frozenset)
    priority: int = 100
    description: str = ""

    def matches(self, request: ActionRequest) -> bool:
        """Return True when this rule applies to ``request``."""
        if self.categories and request.category not in self.categories:
            return False
        if self.workspaces and request.workspace not in self.workspaces:
            return False
        if not fnmatch.fnmatchcase(request.action, self.action_pattern):
            return False
        if request.target and self.target_pattern != "*":
            if not fnmatch.fnmatchcase(request.target, self.target_pattern):
                return False
        elif not request.target and self.target_pattern != "*":
            return False
        return True


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Evaluation outcome returned by a policy engine or safety guard."""

    effect: PermissionEffect
    reason: str
    matched_rule_id: str | None = None
    risk_level: RiskLevel = RiskLevel.LOW

    @property
    def allowed(self) -> bool:
        """Return True when the action may proceed without interactive confirmation."""
        return self.effect == PermissionEffect.ALLOW

    @property
    def requires_approval(self) -> bool:
        """Return True when explicit user confirmation is required."""
        return self.effect == PermissionEffect.REQUIRE_APPROVAL


@dataclass(slots=True)
class PermissionPolicy:
    """Ordered collection of permission rules with explicit deny-by-default fallback."""

    policy_id: str
    rules: list[PolicyRule] = field(default_factory=list)
    default_effect: PermissionEffect = PermissionEffect.DENY
    description: str = ""

    def add_rule(self, rule: PolicyRule) -> None:
        """Append a rule and keep rules sorted by ascending priority."""
        self.rules.append(rule)
        self.rules.sort(key=lambda r: (r.priority, r.rule_id))

    def remove_rule(self, rule_id: str) -> bool:
        """Remove rules matching ``rule_id`` and return True if any were removed."""
        before = len(self.rules)
        self.rules = [r for r in self.rules if r.rule_id != rule_id]
        return len(self.rules) < before

    def evaluate(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate ``request`` against rules; higher-priority DENY wins ties."""
        matching = [rule for rule in self.rules if rule.matches(request)]
        if not matching:
            return PolicyDecision(
                effect=self.default_effect,
                reason=f"No matching rule; default effect '{self.default_effect.value}' applied",
            )

        top_priority = matching[0].priority
        top_group = [rule for rule in matching if rule.priority == top_priority]
        for effect in (
            PermissionEffect.DENY,
            PermissionEffect.REQUIRE_APPROVAL,
            PermissionEffect.ALLOW,
        ):
            for rule in top_group:
                if rule.effect == effect:
                    reason = rule.description or f"Matched rule '{rule.rule_id}' ({effect.value})"
                    return PolicyDecision(
                        effect=effect,
                        reason=reason,
                        matched_rule_id=rule.rule_id,
                    )

        chosen = top_group[0]
        return PolicyDecision(
            effect=chosen.effect,
            reason=chosen.description or f"Matched rule '{chosen.rule_id}'",
            matched_rule_id=chosen.rule_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the policy to a JSON-compatible dictionary."""
        return {
            "policy_id": self.policy_id,
            "default_effect": self.default_effect.value,
            "description": self.description,
            "rules": [
                {
                    "rule_id": r.rule_id,
                    "effect": r.effect.value,
                    "action_pattern": r.action_pattern,
                    "categories": [c.value for c in sorted(r.categories, key=lambda c: c.value)],
                    "target_pattern": r.target_pattern,
                    "workspaces": sorted(r.workspaces),
                    "priority": r.priority,
                    "description": r.description,
                }
                for r in self.rules
            ],
        }


class SafetyGuard(ABC):
    """Abstract interface implemented by runtime safety guards."""

    @abstractmethod
    def check(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate ``request`` and return a ``PolicyDecision``."""

    def enforce(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate ``request`` and raise ``PolicyDeniedError`` unless allowed."""
        decision = self.check(request)
        if decision.effect == PermissionEffect.DENY:
            raise PolicyDeniedError(decision)
        return decision
