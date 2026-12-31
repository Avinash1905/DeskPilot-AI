"""Command allowlist enforcement and argument sanitization for DeskPilot."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import shlex
from typing import Sequence

from deskpilot.safety.base import (
    ActionRequest,
    PermissionEffect,
    PolicyDecision,
    RiskLevel,
    SafetyGuard,
)

_METACHAR_RE = re.compile(r"[;&|`$><\r\n]")
_DANGEROUS_SUBSTRINGS = ("$(", "${", "&&", "||", ">>", "<<", "\x00")


@dataclass(frozen=True, slots=True)
class CommandPolicy:
    """Allowlist and argument restriction policy for a single executable."""

    executable: str
    allowed_subcommands: frozenset[str] = field(default_factory=frozenset)
    denied_flags: frozenset[str] = field(default_factory=frozenset)
    max_args: int = 32
    allow_metacharacters: bool = False
    requires_approval: bool = False


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    """Structured command representation with normalized executable basename."""

    executable: str
    args: tuple[str, ...]
    raw: str

    @property
    def argv(self) -> list[str]:
        """Return the safe ``subprocess`` argument vector."""
        return [self.executable, *self.args]


@dataclass(frozen=True, slots=True)
class CommandDecision:
    """Result returned by ``CommandAllowlist.validate``."""

    allowed: bool
    reason: str
    parsed: ParsedCommand | None = None
    requires_approval: bool = False


def parse_command(command: str | Sequence[str]) -> ParsedCommand:
    """Parse a command string or argv sequence without executing a shell."""
    if isinstance(command, str):
        raw = command
        tokens = shlex.split(command, posix=True)
    else:
        tokens = [str(part) for part in command]
        raw = " ".join(shlex.quote(part) for part in tokens)
    if not tokens:
        raise ValueError("Command is empty")
    exe_name = Path(tokens[0]).name.lower()
    if exe_name.endswith(".exe"):
        exe_name = exe_name[:-4]
    return ParsedCommand(executable=exe_name, args=tuple(tokens[1:]), raw=raw)


def sanitize_args(args: Sequence[str], *, allow_metacharacters: bool = False) -> tuple[str, ...]:
    """Validate and clean command arguments, rejecting shell injection tokens."""
    cleaned: list[str] = []
    for arg in args:
        text = str(arg)
        if "\x00" in text:
            raise ValueError("Null byte detected in command argument")
        if not allow_metacharacters:
            for pattern in _DANGEROUS_SUBSTRINGS:
                if pattern in text:
                    raise ValueError(f"Disallowed shell sequence '{pattern}' in argument '{text}'")
            if _METACHAR_RE.search(text):
                raise ValueError(f"Disallowed shell metacharacter in argument '{text}'")
        cleaned.append(text)
    return tuple(cleaned)


class CommandAllowlist(SafetyGuard):
    """Enforces an explicit executable allowlist with subcommand and flag checks."""

    def __init__(self, policies: Sequence[CommandPolicy] | None = None) -> None:
        self._policies: dict[str, CommandPolicy] = {}
        for policy in policies or []:
            self.register(policy)

    @classmethod
    def default_safe(cls) -> CommandAllowlist:
        """Construct an allowlist pre-seeded with safe read-only developer utilities."""
        return cls(
            [
                CommandPolicy("ls", denied_flags=frozenset(), max_args=16),
                CommandPolicy("cat", max_args=8),
                CommandPolicy("echo", max_args=32),
                CommandPolicy("pwd", max_args=0),
                CommandPolicy(
                    "git",
                    allowed_subcommands=frozenset({"status", "diff", "log", "branch", "show"}),
                    denied_flags=frozenset({"--exec-path", "-c"}),
                    max_args=24,
                ),
                CommandPolicy(
                    "python",
                    denied_flags=frozenset({"-c"}),
                    max_args=24,
                    requires_approval=True,
                ),
            ]
        )

    def register(self, policy: CommandPolicy) -> None:
        """Register or replace an executable policy."""
        self._policies[policy.executable.lower()] = policy

    def validate(self, command: str | Sequence[str]) -> CommandDecision:
        """Validate ``command`` against registered executable and argument policies."""
        try:
            parsed = parse_command(command)
        except ValueError as exc:
            return CommandDecision(allowed=False, reason=f"Invalid command syntax: {exc}")

        policy = self._policies.get(parsed.executable)
        if policy is None:
            return CommandDecision(
                allowed=False,
                reason=f"Executable '{parsed.executable}' is not in the allowlist",
                parsed=parsed,
            )

        if len(parsed.args) > policy.max_args:
            return CommandDecision(
                allowed=False,
                reason=f"Argument count {len(parsed.args)} exceeds max_args={policy.max_args}",
                parsed=parsed,
            )

        try:
            sanitized = sanitize_args(
                parsed.args, allow_metacharacters=policy.allow_metacharacters
            )
        except ValueError as exc:
            return CommandDecision(allowed=False, reason=str(exc), parsed=parsed)

        if policy.allowed_subcommands:
            if not sanitized or sanitized[0] not in policy.allowed_subcommands:
                return CommandDecision(
                    allowed=False,
                    reason=(
                        f"Subcommand for '{parsed.executable}' must be one of "
                        f"{sorted(policy.allowed_subcommands)}"
                    ),
                    parsed=parsed,
                )

        for arg in sanitized:
            flag = arg.split("=", 1)[0]
            if flag in policy.denied_flags:
                return CommandDecision(
                    allowed=False,
                    reason=f"Flag '{flag}' is denied for '{parsed.executable}'",
                    parsed=parsed,
                )

        clean_cmd = ParsedCommand(executable=parsed.executable, args=sanitized, raw=parsed.raw)
        if policy.requires_approval:
            return CommandDecision(
                allowed=True,
                reason=f"Command '{parsed.executable}' requires explicit user approval",
                parsed=clean_cmd,
                requires_approval=True,
            )
        return CommandDecision(
            allowed=True,
            reason=f"Command '{parsed.executable}' approved by allowlist",
            parsed=clean_cmd,
        )

    def check(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate a shell ``ActionRequest`` against this allowlist."""
        cmd = request.params.get("command") or request.target
        if not cmd:
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason="Missing command payload for allowlist check",
                risk_level=RiskLevel.HIGH,
            )
        decision = self.validate(cmd)
        if not decision.allowed:
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason=decision.reason,
                risk_level=RiskLevel.HIGH,
            )
        if decision.requires_approval:
            return PolicyDecision(
                effect=PermissionEffect.REQUIRE_APPROVAL,
                reason=decision.reason,
                risk_level=RiskLevel.MEDIUM,
            )
        return PolicyDecision(
            effect=PermissionEffect.ALLOW,
            reason=decision.reason,
            risk_level=RiskLevel.LOW,
        )
