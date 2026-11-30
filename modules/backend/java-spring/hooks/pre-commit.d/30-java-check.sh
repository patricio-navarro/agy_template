#!/usr/bin/env bash
set -euo pipefail

STAGED_JAVA=$(git diff --cached --name-only --diff-filter=ACM | grep -E '\.(java|kt)$' || true)
if [[ -z "$STAGED_JAVA" ]]; then
  exit 0
fi

if [[ -f "pom.xml" ]]; then
  if [[ -x "./mvnw" ]]; then
    ./mvnw -B -q test-compile
  elif command -v mvn >/dev/null 2>&1; then
    mvn -B -q test-compile
  fi
elif [[ -f "build.gradle" || -f "build.gradle.kts" ]]; then
  if [[ -x "./gradlew" ]]; then
    ./gradlew testClasses --no-daemon -q
  elif command -v gradle >/dev/null 2>&1; then
    gradle testClasses --no-daemon -q
  fi
fi
