"""Provider-agnostic LLM adapter with deterministic offline fallback."""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol, Sequence


def _approx_tokens(text: str) -> int:
    return 0 if not text else max(1, math.ceil(len(text) / 4))


@dataclass(frozen=True)
class LLMMessage:
    """Single chat message passed to an LLM provider."""

    role: str
    content: str


@dataclass(frozen=True)
class LLMResponse:
    """Normalized completion payload returned by LLMAdapter."""

    content: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    used_fallback: bool = False
    error: str | None = None

    @property
    def total_tokens(self) -> int:
        """Return combined prompt and completion token estimate."""
        return self.prompt_tokens + self.completion_tokens


class LLMProvider(Protocol):
    """Protocol implemented by concrete LLM backends."""

    name: str
    model: str

    def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> str:
        """Return a completion string for the given message sequence."""


class CallableLLMProvider:
    """Wraps a plain callable into the LLMProvider protocol."""

    def __init__(
        self,
        fn: Callable[[Sequence[LLMMessage], float, int], str],
        *,
        name: str = "callable",
        model: str = "custom",
    ) -> None:
        self._fn = fn
        self.name = name
        self.model = model

    def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> str:
        return self._fn(messages, temperature, max_tokens)


class DeterministicFallbackProvider:
    """Deterministic local fallback responding via keyword rules and hashes."""

    name = "deterministic-fallback"
    model = "rules-v1"

    def __init__(self, rules: Mapping[str, str] | None = None) -> None:
        self._rules = {k.lower(): v for k, v in (rules or {}).items()}

    def register_rule(self, keyword: str, response: str) -> None:
        """Register a deterministic keyword-to-response rule."""
        self._rules[keyword.strip().lower()] = response

    def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> str:
        """Generate a deterministic completion matching the latest user prompt."""
        del temperature
        prompt = next((m.content for m in reversed(messages) if m.role == "user"), "")
        lowered = prompt.lower()
        for keyword, reply in self._rules.items():
            if keyword in lowered:
                return reply[: max_tokens * 4]
        if "hello" in lowered or "hi" in lowered:
            return "Hello! DeskPilot-AI is running in deterministic offline mode."
        if "summarize" in lowered:
            snippet = " ".join(prompt.split())[:180]
            return f"Summary (offline): {snippet}"
        if "thought" in lowered and "action" in lowered:
            return (
                "Thought: No external LLM is available; returning a safe final response.\n"
                "Final Answer: Unable to invoke remote planner; please configure a provider."
            )
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]
        return f"[offline:{digest}] Acknowledged request: {prompt.strip()[:120]}"


class LLMAdapter:
    """Executes LLM calls with retries, telemetry, and deterministic fallback."""

    def __init__(
        self,
        primary: LLMProvider | None = None,
        fallback: LLMProvider | None = None,
        *,
        max_retries: int = 1,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        self._primary = primary
        self._fallback = fallback or DeterministicFallbackProvider()
        self._max_retries = max_retries
        self._calls = 0
        self._fallbacks = 0
        self._total_tokens = 0

    @property
    def stats(self) -> dict[str, int]:
        """Return cumulative invocation counters."""
        return {
            "calls": self._calls,
            "fallbacks": self._fallbacks,
            "total_tokens": self._total_tokens,
        }

    def chat(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> LLMResponse:
        """Send messages to the primary provider and fall back deterministically on failure."""
        prompt_text = "\n".join(f"{m.role}: {m.content}" for m in messages)
        prompt_tokens = _approx_tokens(prompt_text)
        start = time.monotonic()
        last_error: str | None = None

        if self._primary is not None:
            for _ in range(self._max_retries + 1):
                try:
                    content = self._primary.complete(
                        messages, temperature=temperature, max_tokens=max_tokens
                    )
                    return self._record(
                        content=content,
                        model=self._primary.model,
                        provider=self._primary.name,
                        prompt_tokens=prompt_tokens,
                        latency_ms=(time.monotonic() - start) * 1000.0,
                        used_fallback=False,
                        error=None,
                    )
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"

        fb_content = self._fallback.complete(
            messages, temperature=temperature, max_tokens=max_tokens
        )
        return self._record(
            content=fb_content,
            model=self._fallback.model,
            provider=self._fallback.name,
            prompt_tokens=prompt_tokens,
            latency_ms=(time.monotonic() - start) * 1000.0,
            used_fallback=True,
            error=last_error,
        )

    def complete_text(self, prompt: str, *, system: str = "", max_tokens: int = 512) -> LLMResponse:
        """Convenience wrapper for single-turn text completions."""
        messages: list[LLMMessage] = []
        if system.strip():
            messages.append(LLMMessage(role="system", content=system.strip()))
        messages.append(LLMMessage(role="user", content=prompt))
        return self.chat(messages, max_tokens=max_tokens)

    def _record(
        self,
        *,
        content: str,
        model: str,
        provider: str,
        prompt_tokens: int,
        latency_ms: float,
        used_fallback: bool,
        error: str | None,
    ) -> LLMResponse:
        completion_tokens = _approx_tokens(content)
        self._calls += 1
        if used_fallback:
            self._fallbacks += 1
        self._total_tokens += prompt_tokens + completion_tokens
        return LLMResponse(
            content=content,
            model=model,
            provider=provider,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=round(latency_ms, 2),
            used_fallback=used_fallback,
            error=error,
        )
