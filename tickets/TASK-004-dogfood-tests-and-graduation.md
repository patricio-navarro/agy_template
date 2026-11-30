---
id: TASK-004
title: Dogfood governance harness, tests, and live GitHub graduation
status: in_progress
type: feat
milestone: governance-v2
doc_impact: "updated: README.md, CONTRIBUTING_MODULES.md, AGENTS.md"
branch: ""
updated_at: "2026-11-30T20:40:38Z"
---

## Summary
Wire the closed-loop lifecycle hooks and `.githooks/` into `agy_template` itself, expand the automated test suite (`test_quality_and_tracking.py` and `test_agy_init.py`), update documentation, and run live graduation of `TASK-001`..`TASK-004` to GitHub Issues on `patricio-navarro/agy_template`.

## Acceptance Criteria
- [ ] `scripts/agy_init.py` stages all 5 core hooks, builds `.agents/hooks/quality_gate.json`, validates schemas, and supports `--install-template-hooks`.
- [ ] `README.md`, `CONTRIBUTING_MODULES.md`, `AGENTS.md`, and `core/templates/AGENTS.md.tmpl` reflect the 18-module catalog and closed-loop tracking/quality gates.
- [ ] `agy_template` dogfoods `.agents/hooks/` and `.githooks/` cleanly without drifting from `core/hooks/`.
- [ ] `./agy-init --validate-catalog` and `python3 -m unittest discover -s tests -v` pass 100%.
- [ ] Live graduation migrates `TASK-001`..`TASK-004` to GitHub Issues, removes `tickets/`, and opens a PR referencing the open issue.

## Agent Worklog
- 2026-11-30T21:33:00Z: Created TASK-004 to track dogfooding, tests, docs, and live graduation.
- 2026-11-30T20:36:56Z: Starting agy_init.py integration, documentation updates, dogfooding, and comprehensive test coverage.
- 2026-11-30T20:40:38Z: 63/63 tests and 18-module catalog validation pass; ready to commit and execute live GitHub Issues graduation.
