PYTHON ?= python3
VENV ?= .venv
SRC := src tests

.PHONY: help install lint format typecheck test check clean

help:
	@echo "DeskPilot-AI developer targets:"
	@echo "  install    Install package in editable mode with dev extras"
	@echo "  lint       Run ruff lint checks"
	@echo "  format     Format sources with ruff"
	@echo "  typecheck  Run mypy strict type checks"
	@echo "  test       Execute pytest suite"
	@echo "  check      Run lint, typecheck, and test"
	@echo "  clean      Remove build and cache artifacts"

install:
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	ruff check $(SRC)

format:
	ruff format $(SRC)

typecheck:
	mypy src/deskpilot

test:
	pytest

check: lint typecheck test

clean:
	rm -rf build dist .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	find . -name "__pycache__" -type d -exec rm -rf {} +
