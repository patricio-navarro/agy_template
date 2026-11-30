#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f "agy-init" || ! -f "scripts/agy_init.py" ]]; then
  exit 0
fi

./agy-init --validate-catalog
python3 -m unittest discover -s tests -v
