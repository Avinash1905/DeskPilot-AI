"""PII and secret redaction utilities for DeskPilot logs, traces, and payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


@dataclass(frozen=True, slots=True)
class RedactionRule:
    """Named regex rule replacing matched sensitive values with a placeholder."""

    name: str
    pattern: re.Pattern[str]
    replacement: str = "[REDACTED]"


@dataclass(frozen=True, slots=True)
class RedactionMatch:
    """Metadata describing how many times a rule matched during redaction."""

    rule_name: str
    count: int


@dataclass(slots=True)
class RedactionResult:
    """Redacted output together with match diagnostics."""

    text: str
    matches: list[RedactionMatch] = field(default_factory=list)

    @property
    def redacted_count(self) -> int:
        """Return total replacements applied across all rules."""
        return sum(m.count for m in self.matches)

    @property
    def was_redacted(self) -> bool:
        """Return True if at least one secret or PII token was masked."""
        return self.redacted_count > 0


_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "access_key",
        "private_key",
        "authorization",
        "client_secret",
        "ssn",
    }
)


def default_redaction_rules() -> list[RedactionRule]:
    """Return built-in patterns covering common credentials and PII formats."""
    return [
        RedactionRule(
            "private_key_block",
            re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
            "[REDACTED:PRIVATE_KEY]",
        ),
        RedactionRule(
            "aws_access_key",
            re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
            "[REDACTED:AWS_KEY]",
        ),
        RedactionRule(
            "github_token",
            re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
            "[REDACTED:GITHUB_TOKEN]",
        ),
        RedactionRule(
            "openai_style_key",
            re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
            "[REDACTED:API_KEY]",
        ),
        RedactionRule(
            "bearer_token",
            re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
            "Bearer [REDACTED:TOKEN]",
        ),
        RedactionRule(
            "email",
            re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
            "[REDACTED:EMAIL]",
        ),
        RedactionRule(
            "ssn",
            re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
            "[REDACTED:SSN]",
        ),
        RedactionRule(
            "phone",
            re.compile(r"\b(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b"),
            "[REDACTED:PHONE]",
        ),
        RedactionRule(
            "credit_card",
            re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
            "[REDACTED:CARD]",
        ),
    ]


class LogRedactor:
    """Scrubs secrets and PII from raw log strings and nested structured objects."""

    def __init__(
        self,
        rules: list[RedactionRule] | None = None,
        *,
        sensitive_keys: frozenset[str] | None = None,
    ) -> None:
        self._rules = list(rules) if rules is not None else default_redaction_rules()
        self._sensitive_keys = sensitive_keys or _SENSITIVE_KEYS

    def add_rule(self, rule: RedactionRule) -> None:
        """Append a custom redaction rule."""
        self._rules.append(rule)

    def redact_text(self, text: str) -> RedactionResult:
        """Apply every configured rule sequentially to ``text``."""
        output = text
        matches: list[RedactionMatch] = []
        for rule in self._rules:
            output, count = rule.pattern.subn(rule.replacement, output)
            if count > 0:
                matches.append(RedactionMatch(rule_name=rule.name, count=count))
        return RedactionResult(text=output, matches=matches)

    def redact(self, text: str) -> str:
        """Convenience wrapper returning only the redacted string."""
        return self.redact_text(text).text

    def redact_mapping(self, data: Any) -> Any:
        """Recursively mask sensitive keys and redact string values in nested structures."""
        if isinstance(data, str):
            return self.redact(data)
        if isinstance(data, list):
            return [self.redact_mapping(item) for item in data]
        if isinstance(data, tuple):
            return tuple(self.redact_mapping(item) for item in data)
        if isinstance(data, dict):
            scrubbed: dict[Any, Any] = {}
            for key, value in data.items():
                key_lower = str(key).lower().replace("-", "_")
                if key_lower in self._sensitive_keys:
                    scrubbed[key] = "[REDACTED]"
                else:
                    scrubbed[key] = self.redact_mapping(value)
            return scrubbed
        return data
