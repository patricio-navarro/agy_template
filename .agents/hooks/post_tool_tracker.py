#!/usr/bin/env python3
"""PostToolUse hook recording tracker mutation receipts into .agents/.state/."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))

import tracker_cli  # noqa: E402

COMMAND_MUTATION_PATTERNS = (
    re.compile(r"\bgh\s+issue\s+(?:create|edit|comment|close|reopen)\b"),
    re.compile(r"\bacli\s+jira\s+workitem\s+(?:create|edit|comment|transition)\b"),
    re.compile(r"\bglab\s+issue\s+(?:create|update|note|close)\b"),
    re.compile(r"\btracker_cli\.py\s+(?:create|update|sync)\b"),
    re.compile(r"\bcurl\b.*\b(?:/rest/api/\d+/issue|api\.linear\.app/graphql)\b"),
)

MCP_MUTATION_RE = re.compile(r"(?:create|update|edit|comment|transition|close|add_comment)", re.IGNORECASE)
MCP_TRACKER_RE = re.compile(r"(?:jira|atlassian|linear|github|issue)", re.IGNORECASE)
MCP_GITHUB_ISSUE_RE = re.compile(r"(?:issue|workitem|ticket)", re.IGNORECASE)


def _detect_tracker_mutation(payload: dict[str, Any], tickets_dir: str) -> str | None:
    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        for pat in COMMAND_MUTATION_PATTERNS:
            if pat.search(cmd):
                return f"run_command:{pat.pattern}"
        return None

    if tool_name in ("write_file", "edit_file"):
        raw_path = str(args.get("Path") or args.get("path") or "").replace("\\", "/")
        if re.search(rf"(?:^|/){re.escape(tickets_dir)}/TASK-\d+.*\.md$", raw_path):
            return f"{tool_name}:{Path(raw_path).name}"
        return None

    if tool_name == "call_mcp_tool" or MCP_TRACKER_RE.search(tool_name):
        server = str(args.get("ServerName") or "")
        mcp_tool = str(args.get("ToolName") or tool_name)
        is_github_only = bool(re.search(r"github", f"{server} {mcp_tool}", re.IGNORECASE)) and not bool(
            re.search(r"(?:jira|atlassian|linear)", f"{server} {mcp_tool}", re.IGNORECASE)
        )
        if is_github_only and not MCP_GITHUB_ISSUE_RE.search(mcp_tool):
            return None
        if MCP_TRACKER_RE.search(f"{server} {mcp_tool}") and MCP_MUTATION_RE.search(mcp_tool):
            return f"mcp:{server}/{mcp_tool}"

    return None


def process_post_tool(payload: dict[str, Any]) -> dict[str, Any]:
    """Record a tracker sync receipt when a non-errored tracker mutation occurred."""
    if payload.get("error"):
        return {}

    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or [])]
    cwd = str(payload.get("cwd") or "")
    root = tracker_cli.find_workspace_root(cwd, workspace_paths, __file__)
    cfg = tracker_cli.load_quality_gate_config(root)
    if not cfg or not tracker_cli.is_git_repo(root):
        return {}

    tracker_cfg = cfg.get("tracker") or {}
    tickets_dir = str(tracker_cfg.get("tickets_dir") or "tickets").strip("/") or "tickets"
    mutation_source = _detect_tracker_mutation(payload, tickets_dir)
    if not mutation_source:
        return {}

    branch = tracker_cli.get_git_branch(root)
    if not branch:
        return {}
    ticket_id = tracker_cli.extract_branch_ticket(branch, tracker_cfg) or ""
    if not ticket_id:
        return {}

    step_idx = payload.get("stepIdx")
    tracker_cli.record_sync_receipt(
        root,
        branch=branch,
        ticket_id=ticket_id,
        source="post_tool_use",
        tool_name=mutation_source,
        step_idx=int(step_idx) if isinstance(step_idx, int) else None,
        conversation_id=str(payload.get("conversationId") or ""),
    )
    return {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        process_post_tool(payload)
    except Exception:
        pass
    sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
