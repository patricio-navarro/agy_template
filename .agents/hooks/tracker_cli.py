#!/usr/bin/env python3
"""Shared tracking/governance library and CLI for agy_template lifecycle hooks."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SLUG_RE = re.compile(r"[^a-z0-9]+")
TASK_ID_RE = re.compile(r"^TASK-(\d+)$", re.IGNORECASE)
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
GITHUB_ISSUE_URL_RE = re.compile(r"/issues/(\d+)\b")

VALID_STATUSES = ("open", "in_progress", "blocked", "done")
VALID_TYPES = ("feat", "fix", "refactor", "docs", "test", "chore", "ci", "perf", "build")
DEFAULT_HEADER_REGEX = (
    r"^(feat|fix|refactor|docs|test|chore|ci|perf|build|revert)(\([A-Za-z0-9_#/.-]+\))?!?: .+"
)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp without microseconds."""
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def slugify(text: str) -> str:
    """Convert text into a lowercase kebab-case slug."""
    slug = SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug or "task"


def sanitize_branch_name(branch: str) -> str:
    """Sanitize a Git branch name into a safe filename token."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (branch or "").strip()).strip("_")
    return cleaned or "detached"


def find_workspace_root(
    cwd: str = "",
    workspace_paths: Sequence[str] = (),
    fallback_file: str | Path | None = None,
) -> Path:
    """Resolve the workspace root from hook payload fields or script location."""
    for candidate in workspace_paths:
        if candidate:
            return Path(candidate).resolve()
    if cwd:
        return Path(cwd).resolve()
    if fallback_file is not None:
        resolved = Path(fallback_file).resolve()
        if len(resolved.parents) >= 3 and resolved.parent.name == "hooks" and resolved.parent.parent.name == ".agents":
            return resolved.parents[2]
    return Path.cwd().resolve()


def state_dir(workspace_root: Path) -> Path:
    """Return the gitignored hook state directory for a workspace."""
    return workspace_root / ".agents" / ".state"


def sync_receipt_path(workspace_root: Path, branch: str) -> Path:
    """Return the tracker sync receipt path for a given branch."""
    return state_dir(workspace_root) / f"sync-{sanitize_branch_name(branch)}.json"


def gate_state_path(workspace_root: Path, branch: str) -> Path:
    """Return the Stop-gate fingerprint cache path for a given branch."""
    return state_dir(workspace_root) / f"gate-{sanitize_branch_name(branch)}.json"


def read_json_safe(path: Path) -> dict[str, Any]:
    """Read a JSON object from path, returning an empty dict if missing or invalid."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_json_atomic(path: Path, data: Mapping[str, Any]) -> None:
    """Write JSON atomically using a temporary sibling file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(dict(data), indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_quality_gate_config(workspace_root: Path) -> dict[str, Any]:
    """Load .agents/hooks/quality_gate.json from workspace_root."""
    return read_json_safe(workspace_root / ".agents" / "hooks" / "quality_gate.json")


def is_git_repo(workspace_root: Path) -> bool:
    """Return True if workspace_root is inside a Git working tree."""
    if not workspace_root.exists():
        return False
    proc = subprocess.run(
        ["git", "-C", str(workspace_root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def get_git_branch(workspace_root: Path) -> str:
    """Return current short branch name, or empty string if detached or not a repo."""
    proc = subprocess.run(
        ["git", "-C", str(workspace_root), "symbolic-ref", "--quiet", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def tracker_config_for(
    tracker_id: str,
    params: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return canonical (tracker_cfg, commit_msg_cfg) dicts for an issue-tracker ID."""
    p = dict(params or {})
    if tracker_id == "markdown":
        return (
            {
                "id": "markdown",
                "ticket_regex": r"\bTASK-[0-9]+\b",
                "branch_ticket_regex": r"(?:^|[/_-])(TASK-[0-9]+)(?:[/_-]|$)",
                "branch_convention": "feature/TASK-<id>-<short-slug> or fix/TASK-<id>-<short-slug>",
                "pr_ticket_syntax": "Closes TASK-<id>",
                "tickets_dir": "tickets",
                "params": p,
            },
            {
                "header_regex": DEFAULT_HEADER_REGEX,
                "ticket_required_types": ["feat", "fix", "refactor"],
                "ticket_regex": r"\bTASK-[0-9]+\b",
                "example": "feat(TASK-001): add request rate limiting",
            },
        )
    if tracker_id == "github-issues":
        return (
            {
                "id": "github-issues",
                "ticket_regex": r"(#[0-9]+|\bissue-[0-9]+\b)",
                "branch_ticket_regex": r"(?:^|[/_-])((?:issue-)?[0-9]+)(?:[/_-]|$)",
                "branch_convention": "feature/issue-<id>-<short-slug> or fix/issue-<id>-<short-slug>",
                "pr_ticket_syntax": "Closes #<id>",
                "tickets_dir": "tickets",
                "params": p,
            },
            {
                "header_regex": DEFAULT_HEADER_REGEX,
                "ticket_required_types": ["feat", "fix", "refactor"],
                "ticket_regex": r"(#[0-9]+|\bissue-[0-9]+\b)",
                "example": "feat(#12): add rate limiter to webhook endpoint",
            },
        )
    if tracker_id == "jira":
        key = p.get("JIRA_PROJECT_KEY") or "PROJ"
        return (
            {
                "id": "jira",
                "ticket_regex": rf"\b{re.escape(key)}-[0-9]+\b",
                "branch_ticket_regex": rf"(?:^|[/_-])({re.escape(key)}-[0-9]+)(?:[/_-]|$)",
                "branch_convention": f"feature/{key}-<num>-<short-slug> or fix/{key}-<num>-<short-slug>",
                "pr_ticket_syntax": f"{key}-<num>",
                "tickets_dir": "tickets",
                "params": {"JIRA_PROJECT_KEY": key},
            },
            {
                "header_regex": DEFAULT_HEADER_REGEX,
                "ticket_required_types": ["feat", "fix", "refactor"],
                "ticket_regex": rf"\b{re.escape(key)}-[0-9]+\b",
                "example": f"feat({key}-101): implement health check endpoint",
            },
        )
    if tracker_id == "linear":
        key = p.get("LINEAR_TEAM_KEY") or "TEAM"
        return (
            {
                "id": "linear",
                "ticket_regex": rf"\b{re.escape(key)}-[0-9]+\b",
                "branch_ticket_regex": rf"(?:^|[/_-])({re.escape(key)}-[0-9]+)(?:[/_-]|$)",
                "branch_convention": f"feature/{key}-<num>-<short-slug> or fix/{key}-<num>-<short-slug>",
                "pr_ticket_syntax": f"{key}-<num>",
                "tickets_dir": "tickets",
                "params": {"LINEAR_TEAM_KEY": key},
            },
            {
                "header_regex": DEFAULT_HEADER_REGEX,
                "ticket_required_types": ["feat", "fix", "refactor"],
                "ticket_regex": rf"\b{re.escape(key)}-[0-9]+\b",
                "example": f"feat({key}-123): add session validation",
            },
        )
    raise ValueError(f"Unsupported issue tracker: {tracker_id}")


def extract_branch_ticket(branch: str, tracker_cfg: Mapping[str, Any]) -> str | None:
    """Extract and normalize a tracked ticket identifier from a Git branch name."""
    if not branch:
        return None
    tracker_id = str(tracker_cfg.get("id") or "markdown")
    if tracker_id == "github-issues":
        explicit = re.search(r"(?:^|[/_-])issue-([0-9]+)(?:[/_-]|$)", branch, re.IGNORECASE)
        if explicit:
            return f"#{explicit.group(1)}"
    pattern = str(tracker_cfg.get("branch_ticket_regex") or "")
    if not pattern:
        pattern = tracker_config_for(tracker_id, tracker_cfg.get("params"))[0]["branch_ticket_regex"]
    match = re.search(pattern, branch)
    if not match:
        return None
    raw = match.group(1) if match.lastindex else match.group(0)
    if tracker_id == "github-issues":
        digits = re.sub(r"^issue-", "", raw, flags=re.IGNORECASE)
        return f"#{digits}"
    if tracker_id == "markdown":
        return raw.upper()
    return raw


def _unquote(value: str) -> str:
    val = value.strip()
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        try:
            decoded = json.loads(val)
            if isinstance(decoded, str):
                return decoded
        except Exception:
            pass
        return val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
        return val[1:-1].replace("''", "'")
    return val


def _format_frontmatter_scalar(val: str) -> str:
    """Serialize a YAML frontmatter scalar safely, preventing quote/newline injection."""
    normalized = val.replace("\r\n", "\n").replace("\r", "\n")
    needs_quote = (
        normalized == ""
        or normalized != normalized.strip()
        or normalized[0] in ("-", "[", "{", "*", "&", "!", "|", ">", "%", "@", "`")
        or any(ch in normalized for ch in (":", "#", '"', "'", "\\", "\n", "\t"))
    )
    return json.dumps(normalized) if needs_quote else normalized


def resolve_tickets_dir(workspace_root: Path, tickets_dir: str = "tickets") -> Path:
    """Resolve tickets_dir strictly inside workspace_root without traversal or symlinks."""
    raw = (tickets_dir or "").strip()
    if not raw:
        raise ValueError("tickets_dir must be a non-empty relative path.")
    normalized = raw.replace("\\", "/")
    if Path(raw).is_absolute() or normalized.startswith("/"):
        raise ValueError(f"Refusing absolute tickets_dir path '{tickets_dir}'.")
    parts = [p for p in normalized.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Unsafe relative tickets_dir path blocked: '{tickets_dir}'.")

    base = workspace_root.resolve()
    current = base
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Refusing symlink in tickets_dir path '{tickets_dir}': {current}")
    resolved = current.resolve()
    if resolved == base or not resolved.is_relative_to(base):
        raise ValueError(f"tickets_dir '{tickets_dir}' escapes workspace '{workspace_root}'.")
    return current


STANDARD_META_KEYS = frozenset({"id", "title", "status", "type", "milestone", "doc_impact", "branch", "updated_at"})
STANDARD_SECTIONS = frozenset({"Summary", "Acceptance Criteria", "Agent Worklog"})


def parse_ticket_file(path: Path) -> dict[str, Any]:
    """Parse a Markdown ticket file's YAML frontmatter and structured sections."""
    text = path.read_text(encoding="utf-8")
    match = FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError(f"{path}: missing YAML frontmatter block")

    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = _unquote(v)

    if not meta.get("id") or not meta.get("title"):
        raise ValueError(f"{path}: frontmatter must include non-empty 'id' and 'title'")

    body = text[match.end() :]
    sections: dict[str, list[str]] = {}
    section_order: list[str] = []
    current = "preamble"
    sections[current] = []
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            if current not in sections:
                section_order.append(current)
            sections.setdefault(current, [])
        else:
            sections[current].append(line)

    extra_sections = [
        (name, "\n".join(sections[name]).strip())
        for name in section_order
        if name not in STANDARD_SECTIONS
    ]
    extra_meta = {k: v for k, v in meta.items() if k not in STANDARD_META_KEYS}
    worklog_lines = [ln for ln in sections.get("Agent Worklog", []) if ln.strip().startswith("- ")]
    return {
        **meta,
        "path": str(path),
        "summary": "\n".join(sections.get("Summary", [])).strip(),
        "acceptance_criteria": "\n".join(sections.get("Acceptance Criteria", [])).strip(),
        "worklog": "\n".join(sections.get("Agent Worklog", [])).strip(),
        "worklog_entries": worklog_lines,
        "extra_sections": extra_sections,
        "extra_meta": extra_meta,
        "body": body.strip(),
    }


def _ticket_sort_key(ticket: Mapping[str, Any]) -> tuple[int, str]:
    tid = str(ticket.get("id") or "")
    m = TASK_ID_RE.match(tid)
    return (int(m.group(1)) if m else 10**9, tid)


def load_all_tickets(workspace_root: Path, tickets_dir: str = "tickets") -> list[dict[str, Any]]:
    """Load and sort all TASK-*.md tickets from tickets_dir."""
    tdir = resolve_tickets_dir(workspace_root, tickets_dir)
    if not tdir.is_dir():
        return []
    tickets = [parse_ticket_file(p) for p in sorted(tdir.glob("TASK-*.md"))]
    tickets.sort(key=_ticket_sort_key)
    return tickets


def find_ticket_file(workspace_root: Path, task_id: str, tickets_dir: str = "tickets") -> Path | None:
    """Locate the Markdown file for task_id (e.g., TASK-001)."""
    tdir = resolve_tickets_dir(workspace_root, tickets_dir)
    if not tdir.is_dir():
        return None
    norm = task_id.strip().upper()
    for pattern in (f"{norm}-*.md", f"{norm}.md"):
        matches = sorted(tdir.glob(pattern))
        if matches:
            return matches[0]
    for path in sorted(tdir.glob("TASK-*.md")):
        try:
            if parse_ticket_file(path).get("id", "").upper() == norm:
                return path
        except ValueError:
            continue
    return None


def _render_ticket_markdown(
    meta: Mapping[str, str],
    summary: str,
    criteria: str,
    worklog: str,
    extra_sections: Sequence[tuple[str, str]] = (),
) -> str:
    ordered_keys = ["id", "title", "status", "type", "milestone", "doc_impact", "branch", "updated_at"]
    fm_lines = ["---"]
    for key in ordered_keys:
        fm_lines.append(f"{key}: {_format_frontmatter_scalar(str(meta.get(key, '')))}")
    for key, val in meta.items():
        if key not in ordered_keys:
            fm_lines.append(f"{key}: {_format_frontmatter_scalar(str(val))}")
    fm_lines.append("---")

    parts = [
        "\n".join(fm_lines),
        "",
        "## Summary",
        summary or "<!-- Describe the scope and goal of this ticket -->",
        "",
        "## Acceptance Criteria",
        criteria or "- [ ] Implementation verified by automated checks",
    ]
    for heading, sec_body in extra_sections:
        parts.extend(["", f"## {heading}", sec_body])
    parts.extend(
        [
            "",
            "## Agent Worklog",
            worklog or f"- {utc_now_iso()}: Created ticket.",
            "",
        ]
    )
    return "\n".join(parts)


def create_ticket(
    workspace_root: Path,
    *,
    title: str,
    ticket_type: str = "feat",
    milestone: str = "",
    summary: str = "",
    criteria: Sequence[str] = (),
    status: str = "in_progress",
    branch: str = "",
    tickets_dir: str = "tickets",
) -> dict[str, Any]:
    """Create the next sequential TASK-NNN-<slug>.md ticket file."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Expected one of {VALID_STATUSES}")
    if ticket_type not in VALID_TYPES:
        raise ValueError(f"Invalid type '{ticket_type}'. Expected one of {VALID_TYPES}")

    tdir = resolve_tickets_dir(workspace_root, tickets_dir)
    tdir.mkdir(parents=True, exist_ok=True)
    max_num = 0
    for existing in tdir.glob("TASK-*.md"):
        m = re.match(r"^TASK-(\d+)", existing.name, re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))

    task_id = f"TASK-{max_num + 1:03d}"
    slug = slugify(title)[:48].strip("-") or "task"
    path = tdir / f"{task_id}-{slug}.md"
    now = utc_now_iso()
    effective_branch = branch or get_git_branch(workspace_root)
    if effective_branch in ("main", "master"):
        prefix = "fix" if ticket_type == "fix" else "feature"
        effective_branch = f"{prefix}/{task_id}-{slug}"

    criteria_md = "\n".join(f"- [ ] {c}" for c in criteria) if criteria else "- [ ] Implementation and tests verified"
    worklog_md = f"- {now}: Created {task_id} ({status})."
    meta = {
        "id": task_id,
        "title": title,
        "status": status,
        "type": ticket_type,
        "milestone": milestone,
        "doc_impact": "pending",
        "branch": effective_branch,
        "updated_at": now,
    }
    path.write_text(_render_ticket_markdown(meta, summary, criteria_md, worklog_md), encoding="utf-8")
    return parse_ticket_file(path)


def update_ticket(
    workspace_root: Path,
    task_id: str,
    *,
    status: str | None = None,
    doc_impact: str | None = None,
    note: str | None = None,
    branch: str | None = None,
    tickets_dir: str = "tickets",
) -> dict[str, Any]:
    """Update frontmatter and/or append an Agent Worklog entry to a Markdown ticket."""
    path = find_ticket_file(workspace_root, task_id, tickets_dir)
    if path is None:
        raise FileNotFoundError(f"Ticket '{task_id}' not found under '{tickets_dir}/'.")
    parsed = parse_ticket_file(path)
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Expected one of {VALID_STATUSES}")

    now = utc_now_iso()
    meta = {
        **dict(parsed.get("extra_meta") or {}),
        "id": parsed["id"],
        "title": parsed["title"],
        "status": status if status is not None else parsed.get("status", "open"),
        "type": parsed.get("type", "feat"),
        "milestone": parsed.get("milestone", ""),
        "doc_impact": doc_impact if doc_impact is not None else parsed.get("doc_impact", "pending"),
        "branch": branch if branch is not None else parsed.get("branch", ""),
        "updated_at": now,
    }
    worklog = parsed.get("worklog", "")
    if note:
        entry = f"- {now}: {note}"
        worklog = f"{worklog}\n{entry}".strip() if worklog else entry

    path.write_text(
        _render_ticket_markdown(
            meta,
            parsed.get("summary", ""),
            parsed.get("acceptance_criteria", ""),
            worklog,
            extra_sections=parsed.get("extra_sections") or (),
        ),
        encoding="utf-8",
    )
    return parse_ticket_file(path)


def record_sync_receipt(
    workspace_root: Path,
    *,
    branch: str,
    ticket_id: str,
    source: str,
    doc_impact: str | None = None,
    note: str | None = None,
    tool_name: str = "",
    step_idx: int | None = None,
    conversation_id: str = "",
) -> Path:
    """Persist or update a branch-scoped tracker sync receipt in .agents/.state/."""
    receipt_file = sync_receipt_path(workspace_root, branch)
    existing = read_json_safe(receipt_file)
    now = utc_now_iso()
    updated = {
        **existing,
        "branch": branch,
        "ticket_id": ticket_id or existing.get("ticket_id", ""),
        "last_tracker_sync_at": now,
        "source": source,
    }
    if doc_impact is not None:
        updated["doc_impact"] = doc_impact
    if note:
        notes = list(existing.get("notes") or [])
        notes.append(f"{now}: {note}")
        updated["notes"] = notes[-20:]
    if tool_name:
        updated["last_tool"] = tool_name
    if step_idx is not None:
        updated["last_step_idx"] = step_idx
    if conversation_id:
        updated["conversation_id"] = conversation_id
    write_json_atomic(receipt_file, updated)
    return receipt_file


def _format_remote_issue_body(ticket: Mapping[str, Any]) -> str:
    return "\n".join(
        [
            f"Migrated from local Markdown ticket `{ticket['id']}`.",
            "",
            f"- **Type:** `{ticket.get('type', 'feat')}`",
            f"- **Original Status:** `{ticket.get('status', 'open')}`",
            f"- **Milestone:** `{ticket.get('milestone') or 'none'}`",
            f"- **Branch:** `{ticket.get('branch') or 'unassigned'}`",
            f"- **Documentation Impact:** `{ticket.get('doc_impact') or 'pending'}`",
            "",
            "## Summary",
            ticket.get("summary") or "_No summary provided._",
            "",
            "## Acceptance Criteria",
            ticket.get("acceptance_criteria") or "- [ ] Verified",
            "",
            "## Agent Worklog",
            ticket.get("worklog") or "_No entries recorded._",
        ]
    )


def _existing_gh_labels(repo: str | None) -> set[str]:
    cmd = ["gh", "label", "list", "--json", "name", "--limit", "100"]
    if repo:
        cmd.extend(["--repo", repo])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return set()
    try:
        items = json.loads(proc.stdout)
        return {str(item.get("name")) for item in items if isinstance(item, dict) and item.get("name")}
    except Exception:
        return set()


def _migrate_to_github(tickets: Sequence[Mapping[str, Any]], repo: str | None) -> dict[str, str]:
    available_labels = _existing_gh_labels(repo)
    migrated: dict[str, str] = {}

    for ticket in tickets:
        tid = str(ticket["id"])
        title = f"[{tid}] {ticket['title']}"
        body = _format_remote_issue_body(ticket)
        cmd = ["gh", "issue", "create", "--title", title, "--body", body]
        if repo:
            cmd.extend(["--repo", repo])

        candidate_label = "bug" if ticket.get("type") == "fix" else "enhancement"
        if candidate_label in available_labels:
            cmd.extend(["--label", candidate_label])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"gh issue create failed for {tid}: {proc.stderr.strip() or proc.stdout.strip()}")

        out = proc.stdout.strip()
        m = GITHUB_ISSUE_URL_RE.search(out)
        if not m:
            raise RuntimeError(f"Could not parse issue number from gh output for {tid}: {out}")
        issue_num = m.group(1)
        migrated[tid] = f"#{issue_num}"

        if ticket.get("status") == "done":
            close_cmd = [
                "gh",
                "issue",
                "close",
                issue_num,
                "--comment",
                f"Migrated from local Markdown tracker ({tid}, status: done).",
            ]
            if repo:
                close_cmd.extend(["--repo", repo])
            close_proc = subprocess.run(close_cmd, capture_output=True, text=True, check=False)
            if close_proc.returncode != 0:
                raise RuntimeError(
                    f"gh issue close failed for #{issue_num} ({tid}): {close_proc.stderr.strip() or close_proc.stdout.strip()}"
                )
    return migrated


def _jira_request(
    base_url: str,
    email: str,
    token: str,
    method: str,
    path: str,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + path
    auth = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Basic {auth}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def _migrate_to_jira_rest(
    tickets: Sequence[Mapping[str, Any]],
    jira_key: str,
) -> dict[str, str]:
    base_url = os.environ.get("JIRA_BASE_URL", "").strip()
    email = os.environ.get("JIRA_EMAIL", "").strip()
    token = os.environ.get("JIRA_API_TOKEN", "").strip()
    if not (base_url and email and token):
        raise RuntimeError(
            "Missing JIRA_BASE_URL / JIRA_EMAIL / JIRA_API_TOKEN. "
            "Use --export-only to create issues via Atlassian MCP, then re-run with --mapping-file."
        )
    migrated: dict[str, str] = {}
    for ticket in tickets:
        tid = str(ticket["id"])
        issuetype = "Bug" if ticket.get("type") == "fix" else "Task"
        body_text = _format_remote_issue_body(ticket)
        payload = {
            "fields": {
                "project": {"key": jira_key},
                "summary": f"[{tid}] {ticket['title']}",
                "issuetype": {"name": issuetype},
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": body_text}]}
                    ],
                },
            }
        }
        created = _jira_request(base_url, email, token, "POST", "/rest/api/3/issue", payload)
        issue_key = str(created.get("key") or "")
        if not issue_key:
            raise RuntimeError(f"Jira issue creation did not return a key for {tid}: {created}")
        migrated[tid] = issue_key
        if ticket.get("status") == "done":
            trans = _jira_request(base_url, email, token, "GET", f"/rest/api/3/issue/{issue_key}/transitions")
            done_id = next(
                (t["id"] for t in (trans.get("transitions") or []) if str(t.get("name", "")).lower() == "done"),
                None,
            )
            if done_id:
                _jira_request(
                    base_url,
                    email,
                    token,
                    "POST",
                    f"/rest/api/3/issue/{issue_key}/transitions",
                    {"transition": {"id": done_id}},
                )
    return migrated


def _load_mapping_file(mapping_path: Path, tickets: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    raw = json.loads(mapping_path.read_text(encoding="utf-8"))
    mapping = raw.get("mappings") if isinstance(raw, dict) and isinstance(raw.get("mappings"), dict) else raw
    if not isinstance(mapping, dict):
        raise ValueError(f"Invalid mapping file {mapping_path}: expected JSON object.")
    resolved: dict[str, str] = {}
    for ticket in tickets:
        tid = str(ticket["id"])
        remote_id = str(mapping.get(tid) or "").strip()
        if not remote_id:
            raise ValueError(f"Mapping file {mapping_path} is missing remote ID for {tid}.")
        resolved[tid] = remote_id
    return resolved


def _is_template_checkout(workspace_root: Path) -> bool:
    return (
        (workspace_root / "agy-init").is_file()
        and (workspace_root / "modules" / "categories.json").is_file()
        and (workspace_root / "core" / "templates" / "AGENTS.md.tmpl").is_file()
    )


def _update_tracker_configs_in_place(
    workspace_root: Path,
    target: str,
    params: Mapping[str, str],
) -> None:
    tracker_cfg, commit_msg_cfg = tracker_config_for(target, params)

    qg_path = workspace_root / ".agents" / "hooks" / "quality_gate.json"
    if qg_path.is_file():
        qg = read_json_safe(qg_path)
        qg["tracker"] = tracker_cfg
        write_json_atomic(qg_path, qg)

    cm_path = workspace_root / ".githooks" / "commit-msg.json"
    if cm_path.parent.is_dir():
        write_json_atomic(cm_path, commit_msg_cfg)

    manifest_path = workspace_root / ".agy-manifest.json"
    if manifest_path.is_file():
        manifest = read_json_safe(manifest_path)
        sel = manifest.get("selected_modules")
        if isinstance(sel, dict):
            sel["issue-tracker"] = [target]
        manifest_params = manifest.get("parameters")
        merged_params = dict(manifest_params) if isinstance(manifest_params, dict) else {}
        if target != "jira":
            merged_params.pop("JIRA_PROJECT_KEY", None)
        if target != "linear":
            merged_params.pop("LINEAR_TEAM_KEY", None)
        merged_params.update(params)
        manifest["parameters"] = merged_params
        skills = manifest.get("active_skills")
        if isinstance(skills, list):
            filtered = [s for s in skills if not str(s).startswith("tracker-")]
            filtered.append(f"tracker-{target}")
            manifest["active_skills"] = sorted(set(filtered))
        write_json_atomic(manifest_path, manifest)


def migrate_tickets(
    workspace_root: Path,
    *,
    target: str,
    repo: str | None = None,
    jira_key: str = "PROJ",
    linear_key: str = "TEAM",
    agy_init_path: str | None = None,
    no_reinit: bool = False,
    dry_run: bool = False,
    export_only: str | None = None,
    mapping_file: str | None = None,
    tickets_dir: str = "tickets",
) -> dict[str, Any]:
    """Migrate all Markdown tickets to target tracker, remove tickets/, and update config."""
    if target not in ("github-issues", "jira", "linear"):
        raise ValueError(f"Unsupported migration target '{target}'.")

    tdir = resolve_tickets_dir(workspace_root, tickets_dir)
    tickets = load_all_tickets(workspace_root, tickets_dir)
    if not tickets:
        raise ValueError(f"No Markdown tickets found under '{workspace_root / tickets_dir}'.")

    params: dict[str, str] = {}
    if target == "jira":
        params["JIRA_PROJECT_KEY"] = jira_key
    elif target == "linear":
        params["LINEAR_TEAM_KEY"] = linear_key

    if export_only:
        export_path = Path(export_only)
        export_path.parent.mkdir(parents=True, exist_ok=True)
        export_payload = {
            "target": target,
            "parameters": params,
            "tickets": [
                {
                    "id": t["id"],
                    "title": t["title"],
                    "status": t.get("status", "open"),
                    "type": t.get("type", "feat"),
                    "milestone": t.get("milestone", ""),
                    "doc_impact": t.get("doc_impact", "pending"),
                    "branch": t.get("branch", ""),
                    "summary": t.get("summary", ""),
                    "acceptance_criteria": t.get("acceptance_criteria", ""),
                    "worklog": t.get("worklog", ""),
                    "formatted_body": _format_remote_issue_body(t),
                }
                for t in tickets
            ],
        }
        export_path.write_text(json.dumps(export_payload, indent=2) + "\n", encoding="utf-8")
        return {
            "mode": "export-only",
            "target": target,
            "exported_to": str(export_path),
            "ticket_count": len(tickets),
            "tickets_deleted": False,
        }

    if dry_run:
        return {
            "mode": "dry-run",
            "target": target,
            "parameters": params,
            "tickets": [
                {"id": t["id"], "title": t["title"], "status": t.get("status", "open")}
                for t in tickets
            ],
            "would_delete_tickets_dir": True,
            "would_reinit": not no_reinit and not _is_template_checkout(workspace_root),
        }

    if mapping_file:
        migrated = _load_mapping_file(Path(mapping_file), tickets)
    elif target == "github-issues":
        migrated = _migrate_to_github(tickets, repo)
    elif target == "jira":
        migrated = _migrate_to_jira_rest(tickets, jira_key)
    else:
        raise RuntimeError(
            "Linear direct migration requires --export-only + Linear MCP creation + --mapping-file."
        )

    init_bin: Path | None = None
    if not no_reinit and not _is_template_checkout(workspace_root):
        if agy_init_path:
            init_bin = Path(agy_init_path)
        elif (workspace_root / "agy-init").is_file():
            init_bin = workspace_root / "agy-init"

    reinit_used = False
    if init_bin is not None and init_bin.is_file() and (workspace_root / ".agy-manifest.json").is_file():
        cmd = [str(init_bin), "--issue-tracker", target, "--output-dir", str(workspace_root), "--yes"]
        for k, v in params.items():
            cmd.extend(["--param", f"{k}={v}"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"Re-initialization failed: {proc.stderr.strip() or proc.stdout.strip()}")
        reinit_used = True
    else:
        _update_tracker_configs_in_place(workspace_root, target, params)

    if not tdir.is_symlink() and tdir.is_dir():
        shutil.rmtree(tdir)

    closed = [migrated[t["id"]] for t in tickets if t.get("status") == "done"]
    open_ids = [migrated[t["id"]] for t in tickets if t.get("status") != "done"]
    return {
        "mode": "migrated",
        "target": target,
        "migrated": migrated,
        "closed": closed,
        "open": open_ids,
        "tickets_deleted": True,
        "reinitialized_via_agy_init": reinit_used,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tracker_cli.py", description="Manage repo-native tickets and tracker sync.")
    parser.add_argument("--workspace", help="Override workspace root directory.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create the next TASK-NNN Markdown ticket.")
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--type", dest="ticket_type", default="feat", choices=VALID_TYPES)
    p_create.add_argument("--milestone", default="")
    p_create.add_argument("--summary", default="")
    p_create.add_argument("--criteria", action="append", default=[])
    p_create.add_argument("--status", default="in_progress", choices=VALID_STATUSES)
    p_create.add_argument("--branch", default="")
    p_create.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_create.add_argument("--json", action="store_true")

    p_list = sub.add_parser("list", help="List Markdown tickets.")
    p_list.add_argument("--status", choices=VALID_STATUSES)
    p_list.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_list.add_argument("--json", action="store_true")

    p_show = sub.add_parser("show", help="Show a single Markdown ticket.")
    p_show.add_argument("task_id")
    p_show.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_show.add_argument("--json", action="store_true")

    p_update = sub.add_parser("update", help="Update Markdown ticket status/doc_impact/worklog.")
    p_update.add_argument("task_id")
    p_update.add_argument("--status", choices=VALID_STATUSES)
    p_update.add_argument("--doc-impact")
    p_update.add_argument("--note")
    p_update.add_argument("--branch")
    p_update.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_update.add_argument("--json", action="store_true")

    p_sync = sub.add_parser("sync", help="Record tracker & documentation impact sync for current branch.")
    p_sync.add_argument("--ticket", required=True)
    p_sync.add_argument("--doc-impact")
    p_sync.add_argument("--note")
    p_sync.add_argument("--source", default="cli")
    p_sync.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_sync.add_argument("--json", action="store_true")

    p_mig = sub.add_parser("migrate", help="Migrate all Markdown tickets to GitHub Issues, Jira, or Linear.")
    p_mig.add_argument("--to", required=True, choices=("github-issues", "jira", "linear"))
    p_mig.add_argument("--repo")
    p_mig.add_argument("--jira-key", default="PROJ")
    p_mig.add_argument("--linear-key", default="TEAM")
    p_mig.add_argument("--agy-init")
    p_mig.add_argument("--no-reinit", action="store_true")
    p_mig.add_argument("--dry-run", action="store_true")
    p_mig.add_argument("--export-only")
    p_mig.add_argument("--mapping-file")
    p_mig.add_argument("--dir", dest="tickets_dir", default="tickets")
    p_mig.add_argument("-y", "--yes", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    workspace_root = Path(args.workspace).resolve() if args.workspace else find_workspace_root(fallback_file=__file__)

    try:
        if args.command == "create":
            ticket = create_ticket(
                workspace_root,
                title=args.title,
                ticket_type=args.ticket_type,
                milestone=args.milestone,
                summary=args.summary,
                criteria=args.criteria,
                status=args.status,
                branch=args.branch,
                tickets_dir=args.tickets_dir,
            )
            if args.json:
                print(json.dumps(ticket, indent=2))
            else:
                print(f"Created {ticket['id']}: {ticket['path']} (branch: {ticket['branch']})")
            return 0

        if args.command == "list":
            tickets = load_all_tickets(workspace_root, args.tickets_dir)
            if args.status:
                tickets = [t for t in tickets if t.get("status") == args.status]
            if args.json:
                print(json.dumps(tickets, indent=2))
            elif not tickets:
                print("No tickets found.")
            else:
                print("| ID | Status | Type | Doc Impact | Title |")
                print("| :--- | :--- | :--- | :--- | :--- |")
                for t in tickets:
                    print(
                        f"| {t['id']} | {t.get('status', '')} | {t.get('type', '')} | "
                        f"{t.get('doc_impact', '')} | {t['title']} |"
                    )
            return 0

        if args.command == "show":
            path = find_ticket_file(workspace_root, args.task_id, args.tickets_dir)
            if path is None:
                raise FileNotFoundError(f"Ticket '{args.task_id}' not found.")
            ticket = parse_ticket_file(path)
            if args.json:
                print(json.dumps(ticket, indent=2))
            else:
                print(path.read_text(encoding="utf-8"))
            return 0

        if args.command == "update":
            ticket = update_ticket(
                workspace_root,
                args.task_id,
                status=args.status,
                doc_impact=args.doc_impact,
                note=args.note,
                branch=args.branch,
                tickets_dir=args.tickets_dir,
            )
            branch = get_git_branch(workspace_root) or ticket.get("branch") or "HEAD"
            record_sync_receipt(
                workspace_root,
                branch=branch,
                ticket_id=ticket["id"],
                source="tracker_cli.update",
                doc_impact=args.doc_impact,
                note=args.note,
            )
            if args.json:
                print(json.dumps(ticket, indent=2))
            else:
                print(f"Updated {ticket['id']} (status={ticket['status']}, doc_impact={ticket['doc_impact']})")
            return 0

        if args.command == "sync":
            cfg = load_quality_gate_config(workspace_root)
            tracker_id = str((cfg.get("tracker") or {}).get("id") or "markdown")
            branch = get_git_branch(workspace_root) or "HEAD"
            if tracker_id == "markdown" and find_ticket_file(workspace_root, args.ticket, args.tickets_dir):
                update_ticket(
                    workspace_root,
                    args.ticket,
                    doc_impact=args.doc_impact,
                    note=args.note or "Synced ticket progress.",
                    tickets_dir=args.tickets_dir,
                )
            receipt = record_sync_receipt(
                workspace_root,
                branch=branch,
                ticket_id=args.ticket,
                source=args.source,
                doc_impact=args.doc_impact,
                note=args.note,
            )
            if args.json:
                print(json.dumps(read_json_safe(receipt), indent=2))
            else:
                print(f"Recorded sync for {args.ticket} on branch '{branch}' -> {receipt}")
            return 0

        if args.command == "migrate":
            if not args.dry_run and not args.export_only and not args.yes:
                raise RuntimeError("Live migration modifies remote tracker and deletes tickets/. Pass --yes or --dry-run.")
            result = migrate_tickets(
                workspace_root,
                target=args.to,
                repo=args.repo,
                jira_key=args.jira_key,
                linear_key=args.linear_key,
                agy_init_path=args.agy_init,
                no_reinit=args.no_reinit,
                dry_run=args.dry_run,
                export_only=args.export_only,
                mapping_file=args.mapping_file,
                tickets_dir=args.tickets_dir,
            )
            print(json.dumps(result, indent=2))
            return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
