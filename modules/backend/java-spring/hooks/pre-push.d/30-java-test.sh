#!/usr/bin/env bash
set -euo pipefail

if [[ -f "pom.xml" ]]; then
  if [[ -x "./mvnw" ]]; then
    ./mvnw -B test
  elif command -v mvn >/dev/null 2>&1; then
    mvn -B test
  fi
elif [[ -f "build.gradle" || -f "build.gradle.kts" ]]; then
  if [[ -x "./gradlew" ]]; then
    ./gradlew test --no-daemon
  elif command -v gradle >/dev/null 2>&1; then
    gradle test --no-daemon
  fi
fi
