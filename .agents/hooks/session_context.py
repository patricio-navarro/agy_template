#!/usr/bin/env python3
"""SessionStart hook injecting active tracker, branch, and ticket status context."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))

import tracker_cli  # noqa: E402


def build_session_context(payload: dict[str, Any]) -> dict[str, Any]:
    """Build SessionStart injectSteps summarizing active tracking and quality gates."""
    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or [])]
    cwd = str(payload.get("cwd") or "")
    root = tracker_cli.find_workspace_root(cwd, workspace_paths, __file__)
    cfg = tracker_cli.load_quality_gate_config(root)
    if not cfg or not tracker_cli.is_git_repo(root):
        return {}

    tracker_cfg = cfg.get("tracker") or {}
    tracker_id = str(tracker_cfg.get("id") or "markdown")
    branch_conv = str(tracker_cfg.get("branch_convention") or "feature/<ticket-id>-<short-slug>")
    tickets_dir = str(tracker_cfg.get("tickets_dir") or "tickets")

    branch = tracker_cli.get_git_branch(root)
    ticket_id = tracker_cli.extract_branch_ticket(branch, tracker_cfg) if branch else None

    if not branch or branch in ("main", "master") or not ticket_id:
        open_hint = ""
        if tracker_id == "markdown":
            open_tickets = [
                f"{t['id']} ({t.get('status', 'open')})"
                for t in tracker_cli.load_all_tickets(root, tickets_dir)
                if t.get("status") != "done"
            ]
            if open_tickets:
                open_hint = f" Open tickets: {', '.join(open_tickets[:6])}."
        msg = (
            f"[Governance Active | tracker={tracker_id} | branch={branch or 'detached'}] "
            f"PreToolUse blocks source edits on '{branch or 'main'}' without a tracked ticket branch ({branch_conv})."
            f"{open_hint} Stop gate enforces automated checks, tracker sync, and doc_impact on dirty turns."
        )
    else:
        ticket_detail = ""
        if tracker_id == "markdown":
            tfile = tracker_cli.find_ticket_file(root, ticket_id, tickets_dir)
            if tfile is not None:
                parsed = tracker_cli.parse_ticket_file(tfile)
                ticket_detail = f" (status={parsed.get('status')}, doc_impact={parsed.get('doc_impact')})"
            else:
                ticket_detail = " (WARNING: matching ticket file missing in tickets/)"
        msg = (
            f"[Governance Active | tracker={tracker_id} | branch={branch} | ticket={ticket_id}{ticket_detail}] "
            "Stop gate automatically runs stack checks and requires updated worklog/tracker sync + doc_impact before finishing."
        )

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": msg,
                }
            }
        ]
    }


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        result = build_session_context(payload)
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
