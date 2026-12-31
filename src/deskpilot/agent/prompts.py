"""Prompt templates and budget-aware context packing for DeskPilot-AI."""

from __future__ import annotations

import math
import string
from dataclasses import dataclass
from typing import Mapping, Sequence


def estimate_tokens(text: str) -> int:
    """Estimate token count conservatively (~4 characters per token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


class _StrictFormatter(string.Formatter):
    def get_value(self, key: int | str, args: Sequence[object], kwargs: Mapping[str, object]) -> object:
        if isinstance(key, str) and key not in kwargs:
            raise KeyError(f"Missing required template variable: {key!r}")
        return super().get_value(key, args, kwargs)


@dataclass(frozen=True)
class PromptTemplate:
    """Named prompt template with required-field validation."""

    name: str
    template: str
    description: str = ""

    def required_fields(self) -> tuple[str, ...]:
        """Extract all placeholder names referenced by this template."""
        fields: list[str] = []
        for _, field_name, _, _ in string.Formatter().parse(self.template):
            if field_name and field_name not in fields:
                fields.append(field_name)
        return tuple(fields)

    def render(self, **values: object) -> str:
        """Render the template strictly, raising KeyError on missing values."""
        return _StrictFormatter().vformat(self.template, (), values)


@dataclass(frozen=True)
class ContextSegment:
    """Individual section considered by ContextPacker."""

    name: str
    content: str
    priority: int = 50
    required: bool = False
    order: int = 0


@dataclass(frozen=True)
class PackedContext:
    """Result of fitting context segments into a token budget."""

    text: str
    estimated_tokens: int
    budget_tokens: int
    included: tuple[str, ...]
    truncated: tuple[str, ...]
    dropped: tuple[str, ...]


class ContextPacker:
    """Packs prioritized text segments into a fixed token budget."""

    def __init__(self, max_tokens: int = 2000, *, separator: str = "\n\n") -> None:
        if max_tokens < 16:
            raise ValueError("max_tokens must be >= 16.")
        self._max_tokens = max_tokens
        self._separator = separator

    def pack(self, segments: Sequence[ContextSegment]) -> PackedContext:
        """Select and optionally truncate segments to fit max_tokens."""
        ordered_by_priority = sorted(
            segments,
            key=lambda s: (not s.required, -s.priority, s.order, s.name),
        )
        sep_cost = estimate_tokens(self._separator)
        remaining = self._max_tokens
        selected: dict[str, tuple[ContextSegment, str]] = {}
        truncated: list[str] = []
        dropped: list[str] = []

        for seg in ordered_by_priority:
            body = seg.content.strip()
            if not body:
                continue
            header = f"## {seg.name}\n{body}"
            overhead = sep_cost if selected else 0
            cost = estimate_tokens(header) + overhead
            if cost <= remaining:
                selected[seg.name] = (seg, header)
                remaining -= cost
                continue

            if seg.required or remaining >= 24:
                allowed_tokens = max(8, remaining - overhead)
                allowed_chars = max(32, allowed_tokens * 4)
                clipped = self._truncate_block(header, allowed_chars)
                clip_cost = estimate_tokens(clipped) + overhead
                if clip_cost <= remaining or seg.required:
                    selected[seg.name] = (seg, clipped)
                    remaining = max(0, remaining - clip_cost)
                    truncated.append(seg.name)
                    continue
            dropped.append(seg.name)

        final_blocks = [
            text
            for _, text in sorted(selected.values(), key=lambda pair: (pair[0].order, pair[0].name))
        ]
        packed_text = self._separator.join(final_blocks)
        return PackedContext(
            text=packed_text,
            estimated_tokens=estimate_tokens(packed_text),
            budget_tokens=self._max_tokens,
            included=tuple(s.name for s, _ in sorted(selected.values(), key=lambda pair: (pair[0].order, pair[0].name))),
            truncated=tuple(truncated),
            dropped=tuple(dropped),
        )

    @staticmethod
    def _truncate_block(text: str, max_chars: int) -> str:
        marker = "\n...[truncated]"
        if len(text) <= max_chars:
            return text
        if max_chars <= len(marker):
            return text[:max_chars]
        return text[: max_chars - len(marker)].rstrip() + marker


class PromptLibrary:
    """Registry of built-in and custom DeskPilot prompt templates."""

    def __init__(self, *, load_defaults: bool = True) -> None:
        self._templates: dict[str, PromptTemplate] = {}
        if load_defaults:
            self._register_defaults()

    def register(self, template: PromptTemplate, *, overwrite: bool = True) -> None:
        """Add or update a prompt template."""
        if not overwrite and template.name in self._templates:
            raise ValueError(f"Prompt template already exists: {template.name}")
        self._templates[template.name] = template

    def get(self, name: str) -> PromptTemplate:
        """Retrieve a template by name."""
        if name not in self._templates:
            raise KeyError(f"Unknown prompt template: {name}")
        return self._templates[name]

    def render(self, name: str, **values: object) -> str:
        """Render a named template with provided variables."""
        return self.get(name).render(**values)

    def names(self) -> list[str]:
        """List all registered template names."""
        return sorted(self._templates)

    def _register_defaults(self) -> None:
        defaults = (
            PromptTemplate(
                name="system_core",
                description="Core DeskPilot assistant instructions.",
                template=(
                    "You are DeskPilot-AI, a careful desktop automation assistant.\n"
                    "Workspace: {workspace}\n"
                    "Safety mode: {safety_mode}\n"
                    "Always explain destructive actions before executing them."
                ),
            ),
            PromptTemplate(
                name="react_step",
                description="Single ReAct step decision prompt.",
                template=(
                    "Goal: {goal}\n"
                    "Available tools:\n{tools}\n\n"
                    "History:\n{history}\n\n"
                    "Respond with Thought, Action, Action Input (JSON), or Final Answer."
                ),
            ),
            PromptTemplate(
                name="summarize_run",
                description="Compact execution summary template.",
                template=(
                    "Summarize the following run for goal: {goal}\n"
                    "Outcome: {outcome}\n"
                    "Steps:\n{steps}"
                ),
            ),
            PromptTemplate(
                name="handoff",
                description="Agent-to-agent task handoff brief.",
                template=(
                    "Handoff from {source_agent} to {target_agent}.\n"
                    "Task: {task}\n"
                    "Context:\n{context}"
                ),
            ),
        )
        for tpl in defaults:
            self.register(tpl)
