"""DeskPilot-AI HTTP API package.

All third-party web dependencies (``fastapi``, ``pydantic``, ``httpx``,
``uvicorn``) are optional and guarded so modules remain importable in
minimal test or CLI environments.
"""

from __future__ import annotations

from deskpilot.api.app import APIState, AppConfig, create_app, get_default_state
from deskpilot.api.middleware import (
    RateLimitResult,
    RequestContext,
    TokenBucketLimiter,
    build_security_headers,
    generate_request_id,
)

__all__ = [
    "APIState",
    "AppConfig",
    "RateLimitResult",
    "RequestContext",
    "TokenBucketLimiter",
    "build_security_headers",
    "create_app",
    "generate_request_id",
    "get_default_state",
]
