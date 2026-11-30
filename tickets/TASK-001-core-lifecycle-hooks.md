---
id: TASK-001
title: Core lifecycle hooks and shared tracker CLI
status: done
type: feat
milestone: governance-v2
doc_impact: "updated: AGENTS.md, README.md"
branch: feature/TASK-001-lifecycle-quality-and-tracking
updated_at: "2026-11-30T20:40:38Z"
---

## Summary
Implement zero-dependency Python 3 stdlib lifecycle hooks (`tracker_cli.py`, `session_context.py`, `pre_tool_guard.py` extension, `post_tool_tracker.py`, `post_turn_gate.py`) and wire them in `core/hooks/hooks.template.json` to enforce post-development quality checks and continuous work-tracking/documentation sync.

## Acceptance Criteria
- [ ] `core/hooks/tracker_cli.py` supports `create`, `list`, `show`, `update`, `sync`, and `migrate` plus shared helper functions.
- [ ] `core/hooks/session_context.py` injects active tracker and branch context at `SessionStart`.
- [ ] `core/hooks/pre_tool_guard.py` enforces tracked branches on `write_file`/`edit_file` (hard `deny` on `main`/`master` or untracked branch, exempting `tickets/` and `.agents/.state/`).
- [ ] `core/hooks/post_tool_tracker.py` records tracker mutation receipts under `.agents/.state/`.
- [ ] `core/hooks/post_turn_gate.py` enforces `post_dev_checks`, tracker sync, and `doc_impact` on dirty turns with `executionNum < 3` retry cap and fast-exit on clean read-only turns.

## Agent Worklog
- 2026-11-30T21:33:00Z: Initialized TASK-001 on branch `feature/TASK-001-lifecycle-quality-and-tracking`.
- 2026-11-30T20:34:31Z: Implemented tracker_cli.py, session_context.py, pre_tool_guard.py tracked-branch guard, post_tool_tracker.py, post_turn_gate.py, and hooks.template.json.
- 2026-11-30T20:40:38Z: Verified all 5 core lifecycle hook scripts and hooks.template.json via test_quality_and_tracking.py.
