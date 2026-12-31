"""Shared pytest fixtures for the DeskPilot-AI test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from deskpilot.api.app import APIState, AppConfig


@pytest.fixture()
def workspace_dir(tmp_path: Path) -> Path:
    """Create a disposable workspace directory with sample files."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "downloads").mkdir()
    (tmp_path / "docs" / "notes.txt").write_text("alpha\nbeta\n", encoding="utf-8")
    (tmp_path / "downloads" / "report.pdf").write_bytes(b"%PDF-1.4 sample")
    (tmp_path / "downloads" / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "downloads" / "archive.zip").write_bytes(b"PK\x03\x04")
    return tmp_path


@pytest.fixture()
def api_config(workspace_dir: Path) -> AppConfig:
    """Return an isolated API config bound to ``workspace_dir``."""
    return AppConfig(
        title="DeskPilot-AI Test API",
        version="0.1.0-test",
        workspace_root=str(workspace_dir),
        rate_limit_capacity=100,
        rate_limit_refill=10.0,
    )


@pytest.fixture()
def api_state(api_config: AppConfig) -> APIState:
    """Return a clean in-memory ``APIState`` per test."""
    return APIState(config=api_config)
