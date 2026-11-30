---
id: TASK-002
title: Repo-native markdown issue tracker module and graduation
status: done
type: feat
milestone: governance-v2
doc_impact: "updated: README.md, CONTRIBUTING_MODULES.md"
branch: ""
updated_at: "2026-11-30T20:40:38Z"
---

## Summary
Add `modules/issue-tracker/markdown/` as the zero-setup default issue tracker in `modules/categories.json`, harden `github-issues` commit enforcement, and expose declarative `ticket_regex` / `branch_ticket_regex` metadata across all issue-tracker modules.

## Acceptance Criteria
- [ ] `modules/issue-tracker/markdown/` includes `module.json`, `hooks/commit-msg.json`, and `skills/tracker-markdown/SKILL.md`.
- [ ] `modules/categories.json` sets `markdown` as default for `issue-tracker`.
- [ ] `github-issues/hooks/commit-msg.json` requires `#<id>` or `issue-<id>` on `feat`, `fix`, and `refactor` commits.
- [ ] All issue-tracker `module.json` files declare `ticket_regex` and `branch_ticket_regex`.

## Agent Worklog
- 2026-11-30T21:33:00Z: Created TASK-002 to track the markdown issue-tracker module and tracker parity.
- 2026-11-30T20:35:18Z: Created modules/issue-tracker/markdown/ module, set markdown as default in categories.json, enabled commit-msg ticket enforcement on github-issues, and added ticket regex metadata across all trackers.
- 2026-11-30T20:40:38Z: Verified markdown default module, github-issues commit-msg hardening, and tracker migration.
