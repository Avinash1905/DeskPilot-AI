# DeskPilot-AI API Guide

Base URL (default): `http://127.0.0.1:8000`  
Versioned prefix: `/api/v1`

## System Endpoints

- `GET /health` — Liveness probe returning service name and version.
- `GET /ready` — Readiness probe returning runtime state counts.

## Commands & Tasks

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v1/commands` | Classify, gate, and execute (or dry-run) a natural-language command |
| `GET` | `/api/v1/commands` | List recent commands |
| `GET` | `/api/v1/commands/{id}` | Fetch a single command record |
| `POST` | `/api/v1/tasks` | Create an autonomous agent task with step and token budgets |
| `GET` | `/api/v1/tasks` | List tasks (optional `?status=`) |
| `GET` | `/api/v1/tasks/{id}` | Inspect a task and its trace |
| `POST` | `/api/v1/tasks/{id}/cancel` | Cancel a non-terminal task |

## Workflows & Schedules

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v1/workflows` | Create and validate a DAG workflow |
| `GET` | `/api/v1/workflows` | List workflows |
| `POST` | `/api/v1/workflows/{id}/run` | Trigger a workflow execution |
| `DELETE` | `/api/v1/workflows/{id}` | Delete a workflow |
| `POST` | `/api/v1/schedules` | Attach a 5-field cron schedule to a workflow |
| `GET` | `/api/v1/schedules` | List schedules |

## Approvals, Safety & Audit

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/v1/approvals` | List approvals (optional `?status=pending`) |
| `POST` | `/api/v1/approvals/{id}/decide` | Approve or deny a pending request |
| `GET` | `/api/v1/safety/policy` | Read active runtime safety policy |
| `PATCH` | `/api/v1/safety/policy` | Update safety policy fields |
| `GET` | `/api/v1/audit` | Query recent audit events (`limit`, `outcome`, `risk_level`) |
| `GET` / `POST` / `DELETE` | `/api/v1/notes` | Manage workspace notes |

## Python SDK Example

```python
from deskpilot.api.client import DeskPilotClient

client = DeskPilotClient("http://127.0.0.1:8000")
print(client.health())
res = client.run_command("organize downloads folder", dry_run=True)
print(res["intent"], res["plan"])
```

## CLI Example

```bash
deskpilot serve --host 127.0.0.1 --port 8000
deskpilot run "create a note for sprint planning" --dry-run
deskpilot approvals
deskpilot audit --limit 25
```
