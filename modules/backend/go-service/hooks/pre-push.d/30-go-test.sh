#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f "go.mod" ]] || ! command -v go >/dev/null 2>&1; then
  exit 0
fi

go vet ./...
if command -v golangci-lint >/dev/null 2>&1; then
  golangci-lint run
fi
go test -race ./...
