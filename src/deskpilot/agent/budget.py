"""Token budget and monetary cost tracking for DeskPilot-AI agents."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Mapping


class BudgetExceededError(RuntimeError):
    """Raised when a recorded or projected call exceeds configured limits."""


@dataclass(frozen=True)
class ModelPricing:
    """Cost rates expressed in USD per 1,000 tokens."""

    input_per_1k: float
    output_per_1k: float

    def compute_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Calculate exact USD cost for a token pair."""
        return (
            (max(0, prompt_tokens) / 1000.0) * self.input_per_1k
            + (max(0, completion_tokens) / 1000.0) * self.output_per_1k
        )


DEFAULT_PRICING: dict[str, ModelPricing] = {
    "rules-v1": ModelPricing(0.0, 0.0),
    "small": ModelPricing(0.00015, 0.0006),
    "standard": ModelPricing(0.0015, 0.006),
    "pro": ModelPricing(0.005, 0.015),
}


@dataclass(frozen=True)
class UsageEntry:
    """Single metered LLM usage record."""

    task_id: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class BudgetStatus:
    """Aggregate utilization snapshot against configured limits."""

    tokens_used: int
    token_limit: int | None
    cost_used_usd: float
    cost_limit_usd: float | None
    warning_triggered: bool
    exceeded: bool

    @property
    def remaining_tokens(self) -> int | None:
        if self.token_limit is None:
            return None
        return max(0, self.token_limit - self.tokens_used)

    @property
    def remaining_cost_usd(self) -> float | None:
        if self.cost_limit_usd is None:
            return None
        return round(max(0.0, self.cost_limit_usd - self.cost_used_usd), 6)


class BudgetTracker:
    """Tracks token consumption and USD spend with warning/hard-stop guards."""

    def __init__(
        self,
        *,
        token_limit: int | None = 100_000,
        cost_limit_usd: float | None = 1.0,
        warning_ratio: float = 0.8,
        pricing: Mapping[str, ModelPricing] | None = None,
    ) -> None:
        if token_limit is not None and token_limit < 1:
            raise ValueError("token_limit must be >= 1.")
        if cost_limit_usd is not None and cost_limit_usd <= 0:
            raise ValueError("cost_limit_usd must be > 0.")
        if not (0.0 < warning_ratio <= 1.0):
            raise ValueError("warning_ratio must be in (0, 1].")
        self._token_limit = token_limit
        self._cost_limit = cost_limit_usd
        self._warning_ratio = warning_ratio
        self._pricing = dict(DEFAULT_PRICING)
        if pricing:
            self._pricing.update(pricing)
        self._entries: list[UsageEntry] = []

    def set_pricing(self, model: str, pricing: ModelPricing) -> None:
        """Register or update pricing for a model identifier."""
        self._pricing[model] = pricing

    def can_spend(self, estimated_tokens: int, *, model: str = "standard") -> bool:
        """Return True if an estimated call fits within remaining limits."""
        status = self.status()
        if self._token_limit is not None and status.tokens_used + estimated_tokens > self._token_limit:
            return False
        if self._cost_limit is not None:
            price = self._pricing.get(model, DEFAULT_PRICING["standard"])
            est_cost = price.compute_cost(estimated_tokens, 0)
            if status.cost_used_usd + est_cost > self._cost_limit:
                return False
        return True

    def record(
        self,
        task_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        enforce: bool = True,
    ) -> UsageEntry:
        """Record token consumption and optionally enforce budget ceilings."""
        price = self._pricing.get(model, DEFAULT_PRICING["standard"])
        cost = round(price.compute_cost(prompt_tokens, completion_tokens), 8)
        entry = UsageEntry(
            task_id=task_id,
            model=model,
            prompt_tokens=max(0, prompt_tokens),
            completion_tokens=max(0, completion_tokens),
            cost_usd=cost,
        )
        self._entries.append(entry)
        current = self.status()
        if enforce and current.exceeded:
            raise BudgetExceededError(
                f"Budget exceeded: {current.tokens_used} tokens, ${current.cost_used_usd:.4f} spent."
            )
        return entry

    def status(self) -> BudgetStatus:
        """Compute current token and cost totals against limits."""
        tokens = sum(e.total_tokens for e in self._entries)
        cost = round(sum(e.cost_usd for e in self._entries), 6)
        tok_warn = self._token_limit is not None and tokens >= self._token_limit * self._warning_ratio
        cost_warn = self._cost_limit is not None and cost >= self._cost_limit * self._warning_ratio
        tok_over = self._token_limit is not None and tokens > self._token_limit
        cost_over = self._cost_limit is not None and cost > self._cost_limit
        return BudgetStatus(
            tokens_used=tokens,
            token_limit=self._token_limit,
            cost_used_usd=cost,
            cost_limit_usd=self._cost_limit,
            warning_triggered=bool(tok_warn or cost_warn),
            exceeded=bool(tok_over or cost_over),
        )

    def breakdown_by_task(self) -> dict[str, dict[str, float | int]]:
        """Aggregate token and cost totals grouped by task_id."""
        grouped: dict[str, dict[str, float | int]] = defaultdict(
            lambda: {"calls": 0, "tokens": 0, "cost_usd": 0.0}
        )
        for entry in self._entries:
            bucket = grouped[entry.task_id]
            bucket["calls"] = int(bucket["calls"]) + 1
            bucket["tokens"] = int(bucket["tokens"]) + entry.total_tokens
            bucket["cost_usd"] = round(float(bucket["cost_usd"]) + entry.cost_usd, 6)
        return dict(grouped)

    def format_report(self) -> str:
        """Return a human-readable budget summary."""
        st = self.status()
        tok_part = f"{st.tokens_used}/{st.token_limit}" if st.token_limit else str(st.tokens_used)
        cost_part = f"${st.cost_used_usd:.4f}/${st.cost_limit_usd:.2f}" if st.cost_limit_usd else f"${st.cost_used_usd:.4f}"
        flag = "EXCEEDED" if st.exceeded else ("WARNING" if st.warning_triggered else "OK")
        return f"Budget [{flag}]: tokens={tok_part}, cost={cost_part}, calls={len(self._entries)}"

    def reset(self) -> None:
        """Clear all recorded usage entries."""
        self._entries.clear()
