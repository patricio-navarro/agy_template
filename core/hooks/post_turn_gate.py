#!/usr/bin/env python3
"""Antigravity Stop hook enforcing post-development quality checks, ticket sync, and doc impact."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))

import tracker_cli  # noqa: E402

FILE_URI_MD_RE = re.compile(r"\]\(file:///")
DOC_TOP_FILES = frozenset({"README.md", "CONTRIBUTING_MODULES.md", "AGENTS.md"})


def _is_state_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return norm == ".agents/.state" or norm.startswith(".agents/.state/")


def _is_doc_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return norm.startswith("docs/") or norm in DOC_TOP_FILES


def _git_stdout(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


def _dirty_workspace_files(root: Path) -> list[str]:
    raw = _git_stdout(root, "status", "--porcelain", "--untracked-files=all")
    files: list[str] = []
    for line in raw.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        entry = entry.strip('"')
        if entry and not _is_state_path(entry):
            files.append(entry)
    return sorted(dict.fromkeys(files))


def _resolve_base_ref(root: Path) -> str:
    for candidate in ("main", "master", "origin/main", "origin/master"):
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", candidate],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return candidate
    return ""


def _commits_ahead(root: Path, base_ref: str) -> int:
    if not base_ref:
        return 0
    out = _git_stdout(root, "rev-list", "--count", f"{base_ref}..HEAD").strip()
    return int(out) if out.isdigit() else 0


def _compute_fingerprint(root: Path, head_sha: str, dirty_files: list[str]) -> str:
    h = hashlib.sha256()
    h.update(head_sha.encode("utf-8"))
    for rel in dirty_files:
        h.update(b"\0")
        h.update(rel.encode("utf-8"))
        full = root / rel
        try:
            st = full.stat()
            h.update(f":{st.st_mtime_ns}:{st.st_size}".encode("utf-8"))
        except OSError:
            h.update(b":missing")
    return h.hexdigest()


def _branch_changed_files(root: Path, dirty_files: list[str], branch: str, base_ref: str) -> list[str]:
    committed: list[str] = []
    if base_ref and branch not in ("main", "master"):
        out = _git_stdout(root, "diff", "--name-only", f"{base_ref}...HEAD")
        committed = [ln.strip() for ln in out.splitlines() if ln.strip() and not _is_state_path(ln.strip())]
    return sorted(dict.fromkeys([*committed, *dirty_files]))


def _tail_lines(text: str, limit: int = 20) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return "\n".join(lines[-limit:]) if lines else "(no output)"


def _run_post_dev_checks(
    root: Path,
    checks: list[dict[str, Any]],
    changed_files: list[str],
) -> list[str]:
    failures: list[str] = []
    for check in checks:
        guard_files = [str(g) for g in (check.get("guard_files") or [])]
        if guard_files and not any((root / gf).exists() for gf in guard_files):
            continue

        extensions = tuple(str(ext) for ext in (check.get("extensions") or []))
        if extensions and not any(f.endswith(extensions) for f in changed_files):
            continue

        timeout = int(check.get("timeout") or 45)
        check_name = str(check.get("name") or check.get("id") or "Quality Check")
        for cmd in check.get("commands") or []:
            try:
                proc = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", str(cmd)],
                    cwd=root,
                    timeout=timeout,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                failures.append(f"[{check_name}] Timed out after {timeout}s running `{cmd}`.")
                break
            if proc.returncode != 0:
                diag = _tail_lines((proc.stderr or "") + "\n" + (proc.stdout or ""))
                failures.append(f"[{check_name}] `{cmd}` failed (exit {proc.returncode}):\n{diag}")
                break
    return failures


def _check_markdown_hygiene(root: Path, changed_files: list[str]) -> list[str]:
    bad: list[str] = []
    for rel in changed_files:
        if not rel.endswith(".md"):
            continue
        full = root / rel
        if full.is_file() and FILE_URI_MD_RE.search(full.read_text(encoding="utf-8")):
            bad.append(rel)
    if not bad:
        return []
    return [f"Markdown hygiene violation (`](file:///` link) in: {', '.join(bad)}."]


def _check_tracking_and_docs(
    root: Path,
    cfg: dict[str, Any],
    branch: str,
    changed_files: list[str],
) -> list[str]:
    failures: list[str] = []
    stop_cfg = cfg.get("stop_gate") or {}
    tracker_cfg = cfg.get("tracker") or {}
    tracker_id = str(tracker_cfg.get("id") or "markdown")
    tickets_dir = str(tracker_cfg.get("tickets_dir") or "tickets").strip("/") or "tickets"
    branch_conv = str(tracker_cfg.get("branch_convention") or "feature/<ticket-id>-<short-slug>")

    non_ticket_files = [f for f in changed_files if not f.startswith(f"{tickets_dir}/")]
    if not non_ticket_files:
        return []

    ticket_id = tracker_cli.extract_branch_ticket(branch, tracker_cfg) if branch else None
    require_tracker = bool(stop_cfg.get("require_tracker_sync", True))
    require_doc = bool(stop_cfg.get("require_doc_impact", True))

    if require_tracker and (not branch or branch in ("main", "master") or not ticket_id):
        failures.append(
            f"Tracked-work violation: Changes exist on branch '{branch or 'detached'}' without a valid ticket ID. "
            f"Checkout '{branch_conv}' and link a ticket before finishing."
        )
        return failures

    doc_updated = any(_is_doc_path(f) for f in changed_files)
    non_doc_non_ticket = [f for f in non_ticket_files if not _is_doc_path(f)]

    if tracker_id == "markdown" and ticket_id:
        tfile = tracker_cli.find_ticket_file(root, ticket_id, tickets_dir)
        if tfile is None:
            if require_tracker:
                failures.append(f"Missing Markdown ticket file for '{ticket_id}' under '{tickets_dir}/'.")
            return failures

        rel_ticket = tfile.relative_to(root).as_posix()
        parsed = tracker_cli.parse_ticket_file(tfile)
        if require_tracker:
            if rel_ticket not in changed_files:
                failures.append(
                    f"Ticket '{rel_ticket}' has not been updated for these changes. "
                    f"Run `python3 .agents/hooks/tracker_cli.py update {ticket_id} --note \"...\"`."
                )
            if parsed.get("status") not in ("in_progress", "done", "blocked"):
                failures.append(
                    f"Ticket '{rel_ticket}' still has status '{parsed.get('status')}'. "
                    "Set status to 'in_progress' or 'done'."
                )
            if not parsed.get("worklog_entries"):
                failures.append(f"Ticket '{rel_ticket}' requires an entry under '## Agent Worklog'.")

        if require_doc and non_doc_non_ticket and not doc_updated:
            doc_impact = str(parsed.get("doc_impact") or "").strip()
            if not doc_impact or doc_impact.lower() == "pending":
                failures.append(
                    f"Documentation impact not recorded for '{ticket_id}'. Either update `docs/`/`README.md` "
                    f"or run `python3 .agents/hooks/tracker_cli.py update {ticket_id} --doc-impact \"none: <reason>\"`."
                )
        return failures

    # External issue trackers (github-issues, jira, linear)
    receipt = tracker_cli.read_json_safe(tracker_cli.sync_receipt_path(root, branch)) if branch else {}
    if require_tracker:
        if not receipt.get("last_tracker_sync_at") or (ticket_id and receipt.get("ticket_id") != ticket_id):
            failures.append(
                f"External tracker ({tracker_id}) sync missing for '{ticket_id}' on branch '{branch}'. "
                f"Update the issue via CLI/MCP or record sync with "
                f"`python3 .agents/hooks/tracker_cli.py sync --ticket {ticket_id} --doc-impact \"...\"`."
            )
    if require_doc and non_doc_non_ticket and not doc_updated:
        doc_impact = str(receipt.get("doc_impact") or "").strip()
        if not doc_impact or doc_impact.lower() == "pending":
            failures.append(
                f"Documentation impact not recorded for '{ticket_id}'. Update `docs/`/`README.md` "
                f"or run `python3 .agents/hooks/tracker_cli.py sync --ticket {ticket_id} --doc-impact \"none: <reason>\"`."
            )
    return failures


def evaluate_stop(payload: dict[str, Any]) -> dict[str, str]:
    """Evaluate Stop hook payload and return {} or {'decision': 'continue', 'reason': ...}."""
    if os.environ.get("AGY_SKIP_STOP_GATE") == "1":
        return {}

    term_reason = str(payload.get("terminationReason") or "")
    if term_reason and term_reason != "NO_TOOL_CALL":
        return {}

    workspace_paths = [str(p) for p in (payload.get("workspacePaths") or [])]
    cwd = str(payload.get("cwd") or "")
    root = tracker_cli.find_workspace_root(cwd, workspace_paths, __file__)
    cfg = tracker_cli.load_quality_gate_config(root)
    if not cfg or not tracker_cli.is_git_repo(root):
        return {}

    stop_cfg = cfg.get("stop_gate") or {}
    max_attempts = int(stop_cfg.get("max_auto_fix_attempts") or 3)
    exec_num = int(payload.get("executionNum") or 0)
    if exec_num >= max_attempts:
        return {}

    dirty_files = _dirty_workspace_files(root)
    branch = tracker_cli.get_git_branch(root)
    base_ref = _resolve_base_ref(root)
    head_sha = _git_stdout(root, "rev-parse", "HEAD").strip() or "UNBORN"
    fingerprint = _compute_fingerprint(root, head_sha, dirty_files)

    gate_file = tracker_cli.gate_state_path(root, branch or "HEAD")
    prev_gate = tracker_cli.read_json_safe(gate_file)

    if not dirty_files:
        if branch in ("main", "master") or _commits_ahead(root, base_ref) == 0:
            return {}
        if prev_gate.get("last_passed_fingerprint") == fingerprint:
            return {}

    changed_files = _branch_changed_files(root, dirty_files, branch, base_ref)
    if not changed_files:
        return {}

    failures: list[str] = []
    failures.extend(_check_markdown_hygiene(root, changed_files))
    failures.extend(_run_post_dev_checks(root, list(cfg.get("post_dev_checks") or []), changed_files))
    failures.extend(_check_tracking_and_docs(root, cfg, branch, changed_files))

    if failures:
        bullets = "\n- ".join(failures)
        return {
            "decision": "continue",
            "reason": (
                f"Automated post-development quality & tracking gate failed "
                f"(attempt {exec_num + 1}/{max_attempts}):\n- {bullets}"
            ),
        }

    tracker_cli.write_json_atomic(
        gate_file,
        {
            "last_passed_fingerprint": fingerprint,
            "passed_at": tracker_cli.utc_now_iso(),
            "branch": branch,
        },
    )
    return {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        result = evaluate_stop(payload)
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
