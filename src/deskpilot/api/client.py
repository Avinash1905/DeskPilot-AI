"""Python SDK client for the DeskPilot-AI HTTP API.

Uses ``httpx`` when available and gracefully falls back to Python's standard
library ``urllib.request`` so the client works everywhere without hard runtime
dependencies.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

try:
    import httpx

    HAS_HTTPX = True
except ImportError:  # pragma: no cover - optional dependency
    httpx = None  # type: ignore[assignment]
    HAS_HTTPX = False


class DeskPilotAPIError(RuntimeError):
    """Raised when the DeskPilot-AI API returns a non-success response."""

    def __init__(self, status_code: int, message: str, payload: Any = None) -> None:
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.payload = payload


class DeskPilotClient:
    """Synchronous HTTP client for interacting with DeskPilot-AI."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        *,
        api_prefix: str = "/api/v1",
        api_key: str | None = None,
        timeout: float = 15.0,
        http_client: Any | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_prefix = "/" + api_prefix.strip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._client = http_client

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        return headers

    def _build_url(self, path: str, *, prefixed: bool = True) -> str:
        rel = path if path.startswith("/") else f"/{path}"
        if prefixed:
            return f"{self.base_url}{self.api_prefix}{rel}"
        return f"{self.base_url}{rel}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        prefixed: bool = True,
    ) -> Any:
        url = self._build_url(path, prefixed=prefixed)
        headers = self._headers()

        if self._client is not None:
            response = self._client.request(method, url, json=json_body, headers=headers)
            return self._handle_response(response.status_code, response.text)

        if HAS_HTTPX:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.request(method, url, json=json_body, headers=headers)
            return self._handle_response(response.status_code, response.text)

        body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return self._handle_response(resp.status, raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8") if exc.fp is not None else str(exc)
            return self._handle_response(exc.code, raw)

    @staticmethod
    def _handle_response(status_code: int, raw_text: str) -> Any:
        if status_code == 204 or not raw_text.strip():
            if 200 <= status_code < 300:
                return None
            raise DeskPilotAPIError(status_code, "Empty error response")
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            payload = raw_text
        if 200 <= status_code < 300:
            return payload
        message = (
            payload.get("detail") or payload.get("message") or str(payload)
            if isinstance(payload, dict)
            else str(payload)
        )
        raise DeskPilotAPIError(status_code, message, payload=payload)

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health", prefixed=False)

    def run_command(
        self,
        text: str,
        *,
        dry_run: bool = False,
        actor: str = "sdk-user",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/commands",
            json_body={"text": text, "dry_run": dry_run, "actor": actor},
        )

    def list_commands(self) -> list[dict[str, Any]]:
        return self._request("GET", "/commands")

    def create_task(self, goal: str, *, max_steps: int = 8, token_budget: int = 8000) -> dict[str, Any]:
        return self._request(
            "POST",
            "/tasks",
            json_body={"goal": goal, "max_steps": max_steps, "token_budget": token_budget},
        )

    def list_tasks(self) -> list[dict[str, Any]]:
        return self._request("GET", "/tasks")

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        return self._request("POST", f"/tasks/{task_id}/cancel")

    def list_workflows(self) -> list[dict[str, Any]]:
        return self._request("GET", "/workflows")

    def create_workflow(self, name: str, steps: list[dict[str, Any]], description: str = "") -> dict[str, Any]:
        return self._request(
            "POST",
            "/workflows",
            json_body={"name": name, "description": description, "steps": steps},
        )

    def run_workflow(self, workflow_id: str) -> dict[str, Any]:
        return self._request("POST", f"/workflows/{workflow_id}/run")

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        path = f"/approvals?status={status}" if status else "/approvals"
        return self._request("GET", path)

    def decide_approval(
        self,
        approval_id: str,
        decision: str,
        *,
        reviewer: str = "cli-admin",
        reason: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/approvals/{approval_id}/decide",
            json_body={"decision": decision, "reviewer": reviewer, "reason": reason},
        )

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._request("GET", f"/audit?limit={limit}")

    def get_safety_policy(self) -> dict[str, Any]:
        return self._request("GET", "/safety/policy")

    def list_notes(self) -> list[dict[str, Any]]:
        return self._request("GET", "/notes")

    def create_note(self, title: str, content: str = "", tags: list[str] | None = None) -> dict[str, Any]:
        return self._request(
            "POST",
            "/notes",
            json_body={"title": title, "content": content, "tags": tags or []},
        )
