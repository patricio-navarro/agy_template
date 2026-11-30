#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f "package.json" || ! -d "node_modules" ]]; then
  exit 0
fi

if [[ -f "tsconfig.json" && -x "node_modules/.bin/tsc" ]]; then
  npx --no-install tsc --noEmit
fi
npm run lint --if-present
npm test --if-present
npm run build --if-present
