"""Human-in-the-loop approval gate for risky DeskPilot-AI actions."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, IntEnum
from typing import Any, Callable, Mapping


class ActionRisk(IntEnum):
    """Risk severity tier evaluated by ApprovalGate."""

    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


class ApprovalStatus(str, Enum):
    """Decision state for an approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    AUTO_APPROVED = "auto_approved"
    DENIED = "denied"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ApprovalPolicy:
    """Rules determining which actions require explicit user sign-off."""

    require_approval_at: ActionRisk = ActionRisk.HIGH
    auto_approve_actions: frozenset[str] = frozenset()
    always_require_actions: frozenset[str] = frozenset()
    request_ttl_seconds: float = 300.0

    def needs_approval(self, action: str, risk: ActionRisk) -> bool:
        """Return True when human confirmation is required for an action."""
        if action in self.always_require_actions:
            return True
        if action in self.auto_approve_actions:
            return False
        return risk >= self.require_approval_at


@dataclass(frozen=True)
class ApprovalRequest:
    """Immutable description of a gated action awaiting review."""

    request_id: str
    action: str
    summary: str
    risk: ActionRisk
    arguments: dict[str, Any]
    created_monotonic: float
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


@dataclass(frozen=True)
class ApprovalDecision:
    """Outcome produced by evaluating or resolving an approval request."""

    request_id: str
    action: str
    status: ApprovalStatus
    reviewer: str
    reason: str = ""
    decided_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    @property
    def allowed(self) -> bool:
        """Return True when execution is permitted."""
        return self.status in (ApprovalStatus.APPROVED, ApprovalStatus.AUTO_APPROVED)


ApprovalHandler = Callable[[ApprovalRequest], bool]


class ApprovalGate:
    """Coordinates policy checks, interactive approvals, and decision audits."""

    def __init__(
        self,
        policy: ApprovalPolicy | None = None,
        *,
        handler: ApprovalHandler | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._policy = policy or ApprovalPolicy()
        self._handler = handler
        self._clock = clock
        self._pending: dict[str, ApprovalRequest] = {}
        self._history: list[ApprovalDecision] = []

    @property
    def policy(self) -> ApprovalPolicy:
        """Return the active ApprovalPolicy."""
        return self._policy

    def pending_requests(self) -> list[ApprovalRequest]:
        """Return all non-expired pending approval requests."""
        self.expire_stale()
        return list(self._pending.values())

    def history(self, limit: int = 50) -> list[ApprovalDecision]:
        """Return recent approval decisions."""
        return self._history[-max(1, limit):]

    def evaluate(
        self,
        action: str,
        summary: str,
        *,
        risk: ActionRisk = ActionRisk.MEDIUM,
        arguments: Mapping[str, Any] | None = None,
    ) -> ApprovalDecision:
        """Check policy, invoke handler if configured, or enqueue as pending."""
        self.expire_stale()
        req = ApprovalRequest(
            request_id=uuid.uuid4().hex[:10],
            action=action,
            summary=summary,
            risk=ActionRisk(risk),
            arguments=dict(arguments or {}),
            created_monotonic=self._clock(),
        )
        if not self._policy.needs_approval(action, req.risk):
            decision = ApprovalDecision(
                request_id=req.request_id,
                action=action,
                status=ApprovalStatus.AUTO_APPROVED,
                reviewer="policy",
                reason=f"Risk {req.risk.name} below approval threshold.",
            )
            self._history.append(decision)
            return decision

        if self._handler is not None:
            approved = bool(self._handler(req))
            decision = ApprovalDecision(
                request_id=req.request_id,
                action=action,
                status=ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED,
                reviewer="handler",
                reason="Approved via callback." if approved else "Denied via callback.",
            )
            self._history.append(decision)
            return decision

        self._pending[req.request_id] = req
        return ApprovalDecision(
            request_id=req.request_id,
            action=action,
            status=ApprovalStatus.PENDING,
            reviewer="gate",
            reason="Awaiting explicit human approval.",
        )

    def resolve(
        self,
        request_id: str,
        *,
        approved: bool,
        reviewer: str = "user",
        reason: str = "",
    ) -> ApprovalDecision:
        """Approve or deny a pending request by ID."""
        self.expire_stale()
        req = self._pending.pop(request_id, None)
        if req is None:
            raise KeyError(f"Unknown or expired approval request: {request_id}")
        decision = ApprovalDecision(
            request_id=request_id,
            action=req.action,
            status=ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED,
            reviewer=reviewer,
            reason=reason,
        )
        self._history.append(decision)
        return decision

    def expire_stale(self) -> list[ApprovalDecision]:
        """Mark pending requests past TTL as expired."""
        now = self._clock()
        expired: list[ApprovalDecision] = []
        for req_id in list(self._pending):
            req = self._pending[req_id]
            if now - req.created_monotonic >= self._policy.request_ttl_seconds:
                del self._pending[req_id]
                decision = ApprovalDecision(
                    request_id=req.request_id,
                    action=req.action,
                    status=ApprovalStatus.EXPIRED,
                    reviewer="gate",
                    reason="Approval request exceeded TTL.",
                )
                self._history.append(decision)
                expired.append(decision)
        return expired
