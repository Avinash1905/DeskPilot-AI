"""Tests for API schemas, middleware, SDK client, and FastAPI integration."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from deskpilot.api.app import APIState, AppConfig, HAS_FASTAPI, create_app
from deskpilot.api.client import DeskPilotAPIError, DeskPilotClient
from deskpilot.api.middleware import TokenBucketLimiter, build_security_headers
from deskpilot.api.schemas import CommandRequest, CommandResponse, to_dict


@dataclass
class _StubResponse:
    status_code: int
    text: str


class _StubHTTPClient:
    def __init__(self, status_code: int, payload: object) -> None:
        self.status_code = status_code
        self.payload = payload
        self.calls: list[tuple[str, str, object]] = []

    def request(self, method: str, url: str, json=None, headers=None):  # noqa: A002
        self.calls.append((method, url, json))
        return _StubResponse(self.status_code, json_dumps(self.payload))


def json_dumps(payload: object) -> str:
    return json.dumps(payload)


def test_schema_round_trip() -> None:
    req = CommandRequest(text="create note", dry_run=True)
    dumped = to_dict(req)
    assert dumped["text"] == "create note"
    assert dumped["dry_run"] is True

    resp = CommandResponse(
        id="cmd_1",
        text="create note",
        intent="manage_notes",
        plan=["extract", "store"],
    )
    assert to_dict(resp)["risk_level"] == "low"


def test_token_bucket_limiter_enforces_and_refills() -> None:
    now = 100.0

    def clock() -> float:
        return now

    limiter = TokenBucketLimiter(capacity=2, refill_per_second=1.0, clock=clock)
    assert limiter.check("127.0.0.1").allowed is True
    assert limiter.check("127.0.0.1").allowed is True
    blocked = limiter.check("127.0.0.1")
    assert blocked.allowed is False
    assert blocked.retry_after_seconds > 0

    now += 1.0
    assert limiter.check("127.0.0.1").allowed is True


def test_security_headers_present() -> None:
    headers = build_security_headers()
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"


def test_sdk_client_uses_injected_transport() -> None:
    stub = _StubHTTPClient(200, {"status": "ok", "service": "deskpilot-api", "version": "0.1.0"})
    client = DeskPilotClient("http://localhost:8000", http_client=stub, api_key="secret")
    result = client.health()
    assert result["status"] == "ok"
    assert stub.calls[0][0] == "GET"
    assert stub.calls[0][1] == "http://localhost:8000/health"


def test_sdk_client_raises_on_http_error() -> None:
    stub = _StubHTTPClient(404, {"detail": "Task not found"})
    client = DeskPilotClient("http://localhost:8000", http_client=stub)
    with pytest.raises(DeskPilotAPIError) as exc_info:
        client.cancel_task("tsk_missing")
    assert exc_info.value.status_code == 404
    assert "Task not found" in str(exc_info.value)


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_fastapi_routes_end_to_end(api_config: AppConfig, api_state: APIState) -> None:
    testclient_mod = pytest.importorskip("fastapi.testclient")
    app = create_app(config=api_config, state=api_state)
    with testclient_mod.TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.headers["X-Request-ID"]

        cmd = client.post("/api/v1/commands", json={"text": "create note demo", "dry_run": False})
        assert cmd.status_code == 201
        assert cmd.json()["intent"] == "manage_notes"

        note = client.post("/api/v1/notes", json={"title": "Demo", "content": "Hello"})
        assert note.status_code == 201
        assert len(client.get("/api/v1/notes").json()) == 1
