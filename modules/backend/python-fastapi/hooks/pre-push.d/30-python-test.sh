#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f "pyproject.toml" && ! -f "requirements.txt" ]]; then
  exit 0
fi

if command -v ruff >/dev/null 2>&1; then
  ruff check . && ruff format --check .
fi
if command -v mypy >/dev/null 2>&1; then
  mypy .
fi
if command -v pytest >/dev/null 2>&1; then
  pytest -q
fi
