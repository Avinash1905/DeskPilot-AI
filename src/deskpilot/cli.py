"""Command-line interface for DeskPilot-AI."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from deskpilot.api.app import AppConfig, create_app, get_default_state
from deskpilot.api.client import DeskPilotAPIError, DeskPilotClient
from deskpilot.api.routes_commands import execute_command_logic
from deskpilot.api.schemas import CommandRequest

try:
    import uvicorn

    HAS_UVICORN = True
except ImportError:  # pragma: no cover - optional dependency
    uvicorn = None  # type: ignore[assignment]
    HAS_UVICORN = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deskpilot",
        description="DeskPilot-AI desktop automation CLI.",
    )
    parser.add_argument(
        "--server",
        default="http://127.0.0.1:8000",
        help="DeskPilot-AI API base URL (default: http://127.0.0.1:8000).",
    )
    parser.add_argument("--api-key", default=None, help="Optional API key.")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Execute a natural-language command.")
    run_p.add_argument("text", help="Command text to plan and run.")
    run_p.add_argument("--dry-run", action="store_true", help="Plan without executing.")
    run_p.add_argument("--local", action="store_true", help="Execute in-process without API server.")

    serve_p = sub.add_parser("serve", help="Start the DeskPilot-AI HTTP API server.")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)
    serve_p.add_argument("--reload", action="store_true")

    sub.add_parser("health", help="Check API server health.")

    tasks_p = sub.add_parser("tasks", help="List or create autonomous agent tasks.")
    tasks_p.add_argument("--create", metavar="GOAL", help="Create a new agent task with GOAL.")

    sub.add_parser("workflows", help="List configured workflows.")

    apr_p = sub.add_parser("approvals", help="List or decide pending approvals.")
    apr_p.add_argument("--approve", metavar="ID", help="Approve an approval request by ID.")
    apr_p.add_argument("--deny", metavar="ID", help="Deny an approval request by ID.")
    apr_p.add_argument("--reason", default="", help="Optional decision reason.")

    audit_p = sub.add_parser("audit", help="Print recent safety audit events.")
    audit_p.add_argument("--limit", type=int, default=20)

    return parser


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, default=str))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "serve":
        if not HAS_UVICORN:
            print(
                "Error: uvicorn is not installed. Install with `pip install deskpilot[api]`.",
                file=sys.stderr,
            )
            return 2
        app = create_app(AppConfig())
        uvicorn.run(app, host=args.host, port=args.port, reload=args.reload)
        return 0

    if args.command == "run" and args.local:
        state = get_default_state()
        result = execute_command_logic(
            state,
            CommandRequest(text=args.text, dry_run=args.dry_run, actor="cli-local"),
        )
        _print_json(result)
        return 0

    client = DeskPilotClient(base_url=args.server, api_key=args.api_key)
    try:
        if args.command == "run":
            _print_json(client.run_command(args.text, dry_run=args.dry_run, actor="cli"))
        elif args.command == "health":
            _print_json(client.health())
        elif args.command == "tasks":
            if args.create:
                _print_json(client.create_task(args.create))
            else:
                _print_json(client.list_tasks())
        elif args.command == "workflows":
            _print_json(client.list_workflows())
        elif args.command == "approvals":
            if args.approve:
                _print_json(client.decide_approval(args.approve, "approved", reason=args.reason))
            elif args.deny:
                _print_json(client.decide_approval(args.deny, "denied", reason=args.reason))
            else:
                _print_json(client.list_approvals())
        elif args.command == "audit":
            _print_json(client.list_audit(limit=args.limit))
    except DeskPilotAPIError as exc:
        print(f"API error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Connection error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
