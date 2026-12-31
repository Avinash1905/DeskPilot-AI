# DeskPilot AI

An autonomous desktop copilot and workflow orchestrator featuring natural-language command parsing, safe tool execution with approvals, file/clipboard/window automation adapters, DAG task workflows, macro replay, episodic memory, FastAPI backend, and React console.

## Module Layout

- `src/deskpilot/core/` — config, exceptions, domain models, logging, telemetry, registry, resilience, cache, utils
- `src/deskpilot/commands/` — intent parser, slot extractor, planner, shortcut mapper, macros & history
- `src/deskpilot/tools/` — sandboxed file ops, clipboard, window manager, launcher, notes, calendar & timers
- `src/deskpilot/agent/` — ReAct loop, tool registry, memory, prompt templates, LLM fallback & approval gates
- `src/deskpilot/workflows/` — DAG engine, triggers, cron scheduler, job queue, retries & audit chain
- `src/deskpilot/safety/` — permission policy, path jail, command allowlist, PII redactor & dry-run simulator
- `src/deskpilot/api/` & `cli.py` — FastAPI app, schemas, REST/SSE routes, SDK client & CLI
- `frontend/` — TypeScript/React copilot console
- `tests/`, `infra/`, `.github/workflows/ci.yml`, `docs/`

## Quick Start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## License

MIT
