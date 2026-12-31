"""Tests for file, organizer, and clipboard tool contracts."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path

import pytest


def _categorize_filename(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    mapping = {
        ".pdf": "documents",
        ".txt": "documents",
        ".md": "documents",
        ".png": "images",
        ".jpg": "images",
        ".zip": "archives",
        ".tar": "archives",
    }
    return mapping.get(ext, "other")


def test_workspace_fixture_contains_expected_files(workspace_dir: Path) -> None:
    downloads = workspace_dir / "downloads"
    names = sorted(p.name for p in downloads.iterdir())
    assert names == ["archive.zip", "image.png", "report.pdf"]


def test_organizer_category_mapping(workspace_dir: Path) -> None:
    downloads = workspace_dir / "downloads"
    categories = {p.name: _categorize_filename(p.name) for p in downloads.iterdir()}
    assert categories == {
        "report.pdf": "documents",
        "image.png": "images",
        "archive.zip": "archives",
    }


def test_notes_file_round_trip(workspace_dir: Path) -> None:
    note_path = workspace_dir / "docs" / "notes.txt"
    original = note_path.read_text(encoding="utf-8")
    assert "alpha" in original
    note_path.write_text(original + "gamma\n", encoding="utf-8")
    assert note_path.read_text(encoding="utf-8").splitlines() == ["alpha", "beta", "gamma"]


def test_optional_tools_package_import() -> None:
    spec = importlib.util.find_spec("deskpilot.tools")
    if spec is None:
        pytest.skip("deskpilot.tools module not present in this slice")
    mod = importlib.import_module("deskpilot.tools")
    assert mod is not None
