---
name: tracker-markdown
description: >-
  Manages conflict-free repo-native Markdown tickets under tickets/TASK-NNN-<slug>.md,
  enforces branch, worklog, and doc_impact hygiene, and migrates full ticket
  history to GitHub Issues, Jira, or Linear when graduating off in-repo tracking.
---

# Repo-Native Markdown Tickets Playbook

## 1. Conflict-Free Single Source of Truth

- Store one file per ticket under `tickets/TASK-NNN-<slug>.md` (never maintain a shared mutable backlog index file, so parallel `Workspace: 'share'` branches never conflict).
- Query the live board anytime without a shared index file:
  ```sh
  python3 .agents/hooks/tracker_cli.py list
  ```
- Create a new ticket and switch to its branch before editing repository code:
  ```sh
  python3 .agents/hooks/tracker_cli.py create --title "Add rate limiting" --type feat
  git checkout -b feature/TASK-001-add-rate-limiting
  ```

## 2. Ticket Schema & Mandatory Sync

Every `tickets/TASK-NNN-<slug>.md` file contains YAML frontmatter (`id`, `title`, `status`, `type`, `milestone`, `doc_impact`, `branch`, `updated_at`) plus `## Summary`, `## Acceptance Criteria`, and `## Agent Worklog`.

- Keep status (`open` -> `in_progress` -> `done` or `blocked`), `doc_impact`, and `## Agent Worklog` up to date as you work:
  ```sh
  python3 .agents/hooks/tracker_cli.py update TASK-001 \
    --status in_progress \
    --doc-impact "updated: docs/architecture_decisions.md" \
    --note "Implemented sliding-window limiter and unit tests."
  ```
- If a change has no documentation impact, record the explicit justification: `--doc-impact "none: internal refactor with no API or config changes"`.
- The `Stop` hook blocks turn completion on dirty coding turns until the active ticket's worklog and `doc_impact` (or `docs/`/`README.md`) are updated.

## 3. Graduating to GitHub Issues, Jira, or Linear

When your team is ready to move from in-repo Markdown files to an external tracker:

1. Preview the migration plan without modifying files:
   ```sh
   python3 .agents/hooks/tracker_cli.py migrate --to github-issues --dry-run
   ```
2. Run the live migration (creates **all** tickets in ascending ID order, closes `done` tickets with migration notes, deletes `tickets/`, and switches `.agy-manifest.json` / `.githooks/commit-msg.json` / `quality_gate.json`):
   ```sh
   python3 .agents/hooks/tracker_cli.py migrate --to github-issues --yes
   ```
3. For **Jira** or **Linear** via Atlassian/Linear MCP (when REST/GraphQL API tokens are not in the environment):
   - Export structured ticket payloads:
     ```sh
     python3 .agents/hooks/tracker_cli.py migrate --to jira --jira-key PROJ --export-only /tmp/tickets-export.json
     ```
   - Create each issue via MCP (closing `done` tickets) and save a `{"TASK-001": "PROJ-1", ...}` map to `/tmp/mapping.json`.
   - Finalize cleanup and config switchover:
     ```sh
     python3 .agents/hooks/tracker_cli.py migrate --to jira --jira-key PROJ --mapping-file /tmp/mapping.json --yes
     ```
4. If `agy-init` was pruned during an earlier in-place initialization, re-run `/path/to/agy_template/agy-init --issue-tracker <target> --yes` from your project root afterward to refresh `.agents/skills/` and CI PR templates.
