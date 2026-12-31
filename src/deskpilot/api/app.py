"""FastAPI application factory for DeskPilot-AI.

Uses an in-memory ``APIState`` container by default so routes remain easy to
test and run standalone, while allowing real agent/workflow/safety engines to
be injected via ``create_app(state=...)``.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from deskpilot.api.middleware import register_middleware

try:
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - optional dependency
    FastAPI = None  # type: ignore[assignment,misc]
    JSONResponse = None  # type: ignore[assignment,misc]
    HAS_FASTAPI = False


@dataclass
class AppConfig:
    """Runtime configuration for the DeskPilot-AI HTTP API."""

    title: str = "DeskPilot-AI API"
    version: str = "0.1.0"
    api_prefix: str = "/api/v1"
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    rate_limit_capacity: int = 120
    rate_limit_refill: float = 2.0
    debug: bool = False
    require_api_key: bool = False
    api_key: str | None = None
    workspace_root: str = "."


class APIState:
    """Thread-safe in-memory backing store shared by API routers."""

    def __init__(self, config: AppConfig | None = None) -> None:
        self.config = config or AppConfig()
        self.started_at = time.time()
        self._lock = threading.RLock()
        self.commands: dict[str, dict[str, Any]] = {}
        self.tasks: dict[str, dict[str, Any]] = {}
        self.workflows: dict[str, dict[str, Any]] = {}
        self.schedules: dict[str, dict[str, Any]] = {}
        self.workflow_runs: dict[str, dict[str, Any]] = {}
        self.approvals: dict[str, dict[str, Any]] = {}
        self.audit_events: list[dict[str, Any]] = []
        self.notes: dict[str, dict[str, Any]] = {}
        self.safety_policy: dict[str, Any] = {
            "path_jail_root": self.config.workspace_root,
            "allowed_commands": ["ls", "cat", "grep", "git", "python"],
            "blocked_patterns": ["rm -rf /", "sudo ", "mkfs", "dd if="],
            "require_approval_for_risk": ["high", "critical"],
            "dry_run_default": False,
        }

    def next_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:10]}"

    def record_audit(
        self,
        *,
        action: str,
        actor: str = "system",
        target: str = "",
        risk_level: str = "low",
        outcome: str = "allowed",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": self.next_id("aud"),
            "timestamp": time.time(),
            "action": action,
            "actor": actor,
            "target": target,
            "risk_level": risk_level,
            "outcome": outcome,
            "details": dict(details or {}),
        }
        with self._lock:
            self.audit_events.append(entry)
            if len(self.audit_events) > 5000:
                self.audit_events = self.audit_events[-5000:]
        return entry

    def snapshot_stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "uptime_seconds": round(max(0.0, time.time() - self.started_at), 2),
                "commands_count": len(self.commands),
                "tasks_count": len(self.tasks),
                "workflows_count": len(self.workflows),
                "schedules_count": len(self.schedules),
                "pending_approvals": sum(
                    1 for item in self.approvals.values() if item.get("status") == "pending"
                ),
                "audit_events_count": len(self.audit_events),
                "notes_count": len(self.notes),
            }


_DEFAULT_STATE = APIState()


def get_default_state() -> APIState:
    """Return the process-wide default API state container."""
    return _DEFAULT_STATE


def create_app(
    config: AppConfig | None = None,
    state: APIState | None = None,
) -> Any:
    """Construct and configure the FastAPI application.

    Raises ``RuntimeError`` with a clear installation hint when ``fastapi`` is
    not available in the current environment.
    """
    if not HAS_FASTAPI:
        raise RuntimeError(
            "FastAPI is not installed. Install optional API dependencies with "
            "`pip install deskpilot[api]`."
        )

    cfg = config or (state.config if state is not None else AppConfig())
    api_state = state or APIState(config=cfg)

    app = FastAPI(
        title=cfg.title,
        version=cfg.version,
        debug=cfg.debug,
    )
    app.state.deskpilot = api_state
    app.state.config = cfg
    app.state.limiter = register_middleware(
        app,
        cors_origins=cfg.cors_origins,
        rate_limit_capacity=cfg.rate_limit_capacity,
        rate_limit_refill=cfg.rate_limit_refill,
    )

    @app.get("/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "deskpilot-api",
            "version": cfg.version,
        }

    @app.get("/ready", tags=["system"])
    def ready() -> dict[str, Any]:
        return {
            "status": "ready",
            "stats": api_state.snapshot_stats(),
        }

    @app.exception_handler(KeyError)
    async def handle_not_found(_request: Any, exc: KeyError) -> Any:
        return JSONResponse(
            status_code=404,
            content={"error": "not_found", "message": str(exc)},
        )

    @app.exception_handler(ValueError)
    async def handle_bad_request(_request: Any, exc: ValueError) -> Any:
        return JSONResponse(
            status_code=400,
            content={"error": "validation_error", "message": str(exc)},
        )

    # Register modular routers lazily so core app factory stays decoupled.
    from deskpilot.api.routes_admin import router as admin_router
    from deskpilot.api.routes_commands import router as commands_router
    from deskpilot.api.routes_workflows import router as workflows_router

    app.include_router(commands_router, prefix=cfg.api_prefix)
    app.include_router(workflows_router, prefix=cfg.api_prefix)
    app.include_router(admin_router, prefix=cfg.api_prefix)

    return app
