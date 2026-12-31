"""Smoke tests for DeskPilot-AI package entrypoint and CLI parser."""

from __future__ import annotations

import importlib

from deskpilot import cli


def test_package_is_importable() -> None:
    module = importlib.import_module("deskpilot")
    assert module is not None


def test_cli_parser_recognizes_subcommands() -> None:
    parser = cli.build_parser()
    for argv in (
        ["health"],
        ["run", "list notes", "--dry-run"],
        ["tasks"],
        ["workflows"],
        ["approvals"],
        ["audit", "--limit", "10"],
    ):
        ns = parser.parse_args(argv)
        assert ns.command == argv[0]


def test_cli_local_run_outputs_json(capsys) -> None:
    exit_code = cli.main(["run", "create a note for standup", "--local", "--dry-run"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "manage_notes" in captured.out
    assert "dry-run" in captured.out
