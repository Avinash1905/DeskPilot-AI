"""Application launcher profile registry for DeskPilot-AI."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class LauncherError(ValueError):
    """Raised when a launcher profile or launch invocation is invalid."""


@dataclass(frozen=True)
class AppProfile:
    """Declarative definition for launching a local application."""

    profile_id: str
    name: str
    command: str
    args: tuple[str, ...] = ()
    working_dir: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    description: str = ""
    detached: bool = True

    def validate(self) -> None:
        """Validate profile identifiers and required fields."""
        if not _PROFILE_ID_RE.match(self.profile_id):
            raise LauncherError(f"Invalid profile_id: {self.profile_id!r}")
        if not self.name.strip():
            raise LauncherError("Profile name must not be empty.")
        if not self.command.strip():
            raise LauncherError("Profile command must not be empty.")
        if any(not isinstance(a, str) for a in self.args):
            raise LauncherError("All command arguments must be strings.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize the profile to a JSON-compatible dictionary."""
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "working_dir": self.working_dir,
            "env": dict(self.env),
            "tags": list(self.tags),
            "description": self.description,
            "detached": self.detached,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AppProfile:
        """Construct and validate a profile from a mapping."""
        profile = cls(
            profile_id=str(data["profile_id"]),
            name=str(data["name"]),
            command=str(data["command"]),
            args=tuple(str(x) for x in data.get("args", ())),
            working_dir=data.get("working_dir"),
            env={str(k): str(v) for k, v in data.get("env", {}).items()},
            tags=tuple(str(t).lower() for t in data.get("tags", ())),
            description=str(data.get("description", "")),
            detached=bool(data.get("detached", True)),
        )
        profile.validate()
        return profile


@dataclass(frozen=True)
class LaunchResult:
    """Result metadata returned from a launch attempt."""

    profile_id: str
    resolved_argv: tuple[str, ...]
    cwd: str | None
    started: bool
    dry_run: bool
    pid: int | None = None
    error: str | None = None
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable copy of this result."""
        payload = asdict(self)
        payload["resolved_argv"] = list(self.resolved_argv)
        return payload


class ProfileRegistry:
    """Registry managing application launcher profiles and launch history."""

    def __init__(self, store_path: Path | None = None, max_history: int = 200) -> None:
        self._store_path = store_path
        self._max_history = max(1, max_history)
        self._profiles: dict[str, AppProfile] = {}
        self._history: list[LaunchResult] = []
        if self._store_path is not None and self._store_path.exists():
            self.load()

    def register(self, profile: AppProfile, *, overwrite: bool = True) -> None:
        """Register a validated application profile."""
        profile.validate()
        if not overwrite and profile.profile_id in self._profiles:
            raise LauncherError(f"Profile already exists: {profile.profile_id}")
        self._profiles[profile.profile_id] = profile

    def unregister(self, profile_id: str) -> AppProfile:
        """Remove and return a profile by ID."""
        if profile_id not in self._profiles:
            raise LauncherError(f"Unknown profile: {profile_id}")
        return self._profiles.pop(profile_id)

    def get(self, profile_id: str) -> AppProfile:
        """Fetch a profile by ID."""
        if profile_id not in self._profiles:
            raise LauncherError(f"Unknown profile: {profile_id}")
        return self._profiles[profile_id]

    def list_profiles(self, *, tag: str | None = None) -> list[AppProfile]:
        """Return sorted profiles, optionally filtered by tag."""
        profiles = list(self._profiles.values())
        if tag is not None:
            wanted = tag.strip().lower()
            profiles = [p for p in profiles if wanted in p.tags]
        return sorted(profiles, key=lambda p: (p.name.lower(), p.profile_id))

    def search(self, query: str) -> list[AppProfile]:
        """Find profiles matching a case-insensitive substring query."""
        needle = query.strip().lower()
        if not needle:
            return self.list_profiles()
        matches: list[AppProfile] = []
        for profile in self._profiles.values():
            haystack = " ".join(
                [profile.profile_id, profile.name, profile.description, *profile.tags]
            ).lower()
            if needle in haystack:
                matches.append(profile)
        return sorted(matches, key=lambda p: p.profile_id)

    def resolve_command(
        self,
        profile_id: str,
        *,
        variables: Mapping[str, str] | None = None,
        extra_args: Sequence[str] = (),
        require_binary: bool = True,
    ) -> tuple[str, ...]:
        """Resolve executable path and format argument placeholders."""
        profile = self.get(profile_id)
        executable = shutil.which(profile.command) or profile.command
        if require_binary and not Path(executable).exists() and shutil.which(profile.command) is None:
            raise LauncherError(f"Executable not found for profile {profile_id}: {profile.command}")
        fmt_vars = dict(variables or {})
        try:
            formatted = [arg.format_map(fmt_vars) for arg in profile.args]
        except KeyError as exc:
            raise LauncherError(f"Missing placeholder variable {exc} for {profile_id}") from exc
        return (executable, *formatted, *[str(a) for a in extra_args])

    def launch(
        self,
        profile_id: str,
        *,
        variables: Mapping[str, str] | None = None,
        extra_args: Sequence[str] = (),
        dry_run: bool = False,
    ) -> LaunchResult:
        """Launch a registered application or return the resolved dry-run result."""
        profile = self.get(profile_id)
        argv = self.resolve_command(
            profile_id,
            variables=variables,
            extra_args=extra_args,
            require_binary=not dry_run,
        )
        cwd = str(Path(profile.working_dir).expanduser()) if profile.working_dir else None
        if cwd is not None and not dry_run and not Path(cwd).is_dir():
            result = LaunchResult(
                profile_id=profile_id,
                resolved_argv=argv,
                cwd=cwd,
                started=False,
                dry_run=False,
                error=f"Working directory does not exist: {cwd}",
            )
            self._record(result)
            return result
        if dry_run:
            result = LaunchResult(
                profile_id=profile_id,
                resolved_argv=argv,
                cwd=cwd,
                started=False,
                dry_run=True,
            )
            self._record(result)
            return result
        merged_env = dict(os.environ)
        merged_env.update(profile.env)
        try:
            if profile.detached:
                proc = subprocess.Popen(
                    list(argv),
                    cwd=cwd,
                    env=merged_env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
            else:
                proc = subprocess.Popen(list(argv), cwd=cwd, env=merged_env)
            result = LaunchResult(
                profile_id=profile_id,
                resolved_argv=argv,
                cwd=cwd,
                started=True,
                dry_run=False,
                pid=proc.pid,
            )
        except OSError as exc:
            result = LaunchResult(
                profile_id=profile_id,
                resolved_argv=argv,
                cwd=cwd,
                started=False,
                dry_run=False,
                error=str(exc),
            )
        self._record(result)
        return result

    def history(self, limit: int = 20) -> list[LaunchResult]:
        """Return the most recent launch results."""
        return self._history[-max(1, limit):]

    def _record(self, result: LaunchResult) -> None:
        self._history.append(result)
        if len(self._history) > self._max_history:
            del self._history[: len(self._history) - self._max_history]

    def save(self, path: Path | None = None) -> Path:
        """Persist profiles and history as JSON."""
        target = path or self._store_path
        if target is None:
            raise LauncherError("No store_path configured for ProfileRegistry.")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "profiles": [p.to_dict() for p in self.list_profiles()],
            "history": [h.to_dict() for h in self._history],
        }
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(target)
        return target

    def load(self, path: Path | None = None) -> int:
        """Load profiles from JSON and return the count loaded."""
        target = path or self._store_path
        if target is None:
            raise LauncherError("No store_path configured for ProfileRegistry.")
        data = json.loads(target.read_text(encoding="utf-8"))
        loaded: dict[str, AppProfile] = {}
        for item in data.get("profiles", []):
            profile = AppProfile.from_dict(item)
            loaded[profile.profile_id] = profile
        self._profiles = loaded
        return len(loaded)
