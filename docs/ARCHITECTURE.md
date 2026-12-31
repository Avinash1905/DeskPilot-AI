# DeskPilot-AI Architecture

DeskPilot-AI is organized into cohesive, loosely coupled layers so core logic, safety controls, and the HTTP API remain testable with minimal required dependencies.

## High-Level Layers

```text
+--------------------------------------------------+
|          React UI (frontend/)  /  CLI            |
+------------------------+-------------------------+
                         | HTTP / JSON (/api/v1)
+------------------------v-------------------------+
|    FastAPI App Factory & Middleware (api/)       |
|  - Request IDs, security headers, rate limiter   |
|  - Guarded optional deps (fastapi/pydantic)      |
+------------------------+-------------------------+
                         |
+------------------------v-------------------------+
|           Routers & Pure Logic Handlers          |
|  - Commands & Agent Tasks (routes_commands.py)   |
|  - Workflows & Schedules  (routes_workflows.py)  |
|  - Approvals, Safety, Audit (routes_admin.py)    |
+------------------------+-------------------------+
                         |
+------------------------v-------------------------+
|      Runtime State & Core Domain Subsystems      |
|  - APIState (in-memory store + audit ring buffer)|
|  - Safety policies, path jail, allowlists        |
|  - File/organizer/clipboard tools & agent loop   |
+--------------------------------------------------+
```

## Key Design Decisions

1. **Guarded optional dependencies**: `fastapi`, `pydantic`, `httpx`, and `uvicorn` are imported inside `try/except ImportError` blocks. Pure-Python dataclasses and `urllib.request` fallbacks allow core logic and SDK usage in lightweight environments.
2. **Framework-agnostic domain functions**: Each router delegates to testable Python helpers (`execute_command_logic`, `validate_dag`, `decide_approval_logic`) that accept `APIState` directly.
3. **Human-in-the-loop by default**: High- and critical-risk commands transition to `waiting_approval` and create a pending approval record instead of executing immediately.
4. **Structured auditability**: Every command, workflow creation/run, approval decision, and safety policy update appends an immutable audit event to `APIState.audit_events`.
