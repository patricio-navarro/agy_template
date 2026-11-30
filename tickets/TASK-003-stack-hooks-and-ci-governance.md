---
id: TASK-003
title: Stack post-dev checks, pre-push hooks, and CI PR governance
status: done
type: feat
milestone: governance-v2
doc_impact: "updated: CONTRIBUTING_MODULES.md"
branch: ""
updated_at: "2026-11-30T20:40:38Z"
---

## Summary
Add declarative `post_dev_checks` and `hooks/pre-push.d/` scripts across app/data modules, add `pre-commit.d/30-java-check.sh` for `java-spring`, and add PR/MR governance checks to GitHub, GitLab, and Bitbucket CI renderers.

## Acceptance Criteria
- [ ] App and data modules declare Day-0 safe `post_dev_checks` with `guard_files` and `extensions`.
- [ ] `pre-push.d` verification scripts exist for Python, Node/Next/React, Go, and Java modules, plus `java-spring` `pre-commit.d/30-java-check.sh`.
- [ ] GitHub, GitLab, and Bitbucket `render.py` generators include PR/MR ticket & markdown hygiene governance without breaking existing workflow contracts.

## Agent Worklog
- 2026-11-30T21:33:00Z: Created TASK-003 to track stack hook parity and CI PR governance.
- 2026-11-30T20:35:18Z: Starting stack post_dev_checks, pre-push.d hooks, java pre-commit hook, and CI PR governance.
- 2026-11-30T20:36:56Z: Added post_dev_checks, pre-push.d hooks across app/data stacks, java-spring pre-commit.d hook, and CI PR/MR governance across GitHub, GitLab, and Bitbucket renderers.
- 2026-11-30T20:40:38Z: Verified stack post_dev_checks, pre-push.d hooks, java pre-commit hook, and CI PR/MR governance.
