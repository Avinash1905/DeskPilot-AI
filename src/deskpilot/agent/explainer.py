"""Human-readable action explanation generator for DeskPilot-AI."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class VerbosityLevel(str, Enum):
    """Detail level for generated action explanations."""

    BRIEF = "brief"
    STANDARD = "standard"
    DETAILED = "detailed"


@dataclass(frozen=True)
class ActionContext:
    """Metadata describing an action about to be executed or audited."""

    action: str
    arguments: dict[str, Any]
    reason: str = ""
    risk_level: str = "low"
    reversible: bool = True
    affected_items: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActionExplanation:
    """Structured explanation rendered for UI prompts or audit logs."""

    headline: str
    summary: str
    impact: str
    reversibility: str
    parameters_text: str

    def render(self, verbosity: VerbosityLevel = VerbosityLevel.STANDARD) -> str:
        """Render the explanation at the requested verbosity level."""
        if verbosity == VerbosityLevel.BRIEF:
            return self.headline
        if verbosity == VerbosityLevel.STANDARD:
            return f"{self.headline}\n{self.summary}\nImpact: {self.impact}"
        parts = [
            f"### {self.headline}",
            self.summary,
            f"- **Impact:** {self.impact}",
            f"- **Reversibility:** {self.reversibility}",
        ]
        if self.parameters_text:
            parts.append(f"- **Parameters:** {self.parameters_text}")
        return "\n".join(parts)


_ACTION_TEMPLATES: dict[str, str] = {
    "launch_app": "Launch application '{profile_id}'",
    "create_note": "Create markdown note '{title}'",
    "update_note": "Update markdown note '{slug}'",
    "delete_note": "Delete markdown note '{slug}'",
    "add_todo": "Add todo item '{title}'",
    "complete_todo": "Mark todo #{item_id} as completed",
    "start_timer": "Start focus timer ({duration_seconds}s)",
    "create_archive": "Create archive '{output_path}'",
    "extract_archive": "Extract archive '{archive_path}' into '{dest_dir}'",
    "create_snapshot": "Create workspace snapshot labeled '{label}'",
    "restore_snapshot": "Restore workspace from snapshot '{snapshot_id}'",
    "regex_replace": "Replace matches of '{pattern}' in text buffer",
}


class ActionExplainer:
    """Generates plain-English explanations for agent tool invocations."""

    def __init__(self, custom_templates: Mapping[str, str] | None = None) -> None:
        self._templates = dict(_ACTION_TEMPLATES)
        if custom_templates:
            self._templates.update(custom_templates)

    def register_template(self, action: str, template: str) -> None:
        """Register or override a headline template for an action name."""
        self._templates[action.strip()] = template

    def explain(self, context: ActionContext) -> ActionExplanation:
        """Produce a structured explanation for the given action context."""
        headline = self._format_headline(context.action, context.arguments)
        summary = self._build_summary(context)
        impact = self._build_impact(context)
        reversibility = (
            "Reversible — changes can be undone or restored."
            if context.reversible
            else "Irreversible — verify parameters carefully before proceeding."
        )
        params_text = self._format_params(context.arguments)
        return ActionExplanation(
            headline=headline,
            summary=summary,
            impact=impact,
            reversibility=reversibility,
            parameters_text=params_text,
        )

    def explain_batch(
        self,
        contexts: list[ActionContext],
        *,
        verbosity: VerbosityLevel = VerbosityLevel.STANDARD,
    ) -> str:
        """Render a numbered sequence of explanations for multi-step plans."""
        if not contexts:
            return "No actions planned."
        lines: list[str] = []
        for idx, ctx in enumerate(contexts, start=1):
            rendered = self.explain(ctx).render(verbosity)
            indented = rendered.replace("\n", "\n   ")
            lines.append(f"{idx}. {indented}")
        return "\n".join(lines)

    def _format_headline(self, action: str, args: Mapping[str, Any]) -> str:
        template = self._templates.get(action)
        if template:
            safe_args = _SafeFormatDict({k: str(v) for k, v in args.items()})
            return template.format_map(safe_args)
        readable = action.replace("_", " ").replace("-", " ").capitalize()
        return f"Execute action: {readable}"

    @staticmethod
    def _build_summary(context: ActionContext) -> str:
        base = context.reason.strip()
        risk_note = f"Classified as {context.risk_level.upper()} risk."
        if base:
            return f"Reason: {base} ({risk_note})"
        return f"Automated step requested by DeskPilot-AI. {risk_note}"

    @staticmethod
    def _build_impact(context: ActionContext) -> str:
        count = len(context.affected_items)
        if count == 0:
            return "No specific files or records listed."
        preview = ", ".join(context.affected_items[:4])
        suffix = f" (+{count - 4} more)" if count > 4 else ""
        return f"Affects {count} item(s): {preview}{suffix}."

    @staticmethod
    def _format_params(args: Mapping[str, Any]) -> str:
        if not args:
            return ""
        pairs: list[str] = []
        for key, value in sorted(args.items()):
            rendered = repr(value)
            if len(rendered) > 60:
                rendered = rendered[:57] + "..."
            pairs.append(f"{key}={rendered}")
        return ", ".join(pairs)


class _SafeFormatDict(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return f"<{key}>"
