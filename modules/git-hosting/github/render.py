"""Dynamic renderer for GitHub Actions CI, PR template, and Dependabot."""

from __future__ import annotations

from typing import Any


_RUNTIME_SETUPS: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    ("python", "Python", "actions/setup-python@v5", "python-version", ()),
    ("node", "Node.js", "actions/setup-node@v4", "node-version", ()),
    ("java", "Java", "actions/setup-java@v4", "java-version", ("distribution: 'temurin'",)),
    ("go", "Go", "actions/setup-go@v5", "go-version", ()),
)


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _render_runtime_steps(runtimes: dict[str, Any], caches: list[str]) -> list[str]:
    """Render GitHub Actions setup-* steps for runtimes declared by a CI job."""
    lines: list[str] = []
    for key, label, action, version_key, extra_with in _RUNTIME_SETUPS:
        if key not in runtimes:
            continue
        ver = runtimes[key]
        lines.extend(
            [
                f"      - name: Set up {label} {ver}",
                f"        uses: {action}",
                "        with:",
                *(f"          {entry}" for entry in extra_with),
                f"          {version_key}: {_yaml_quote(str(ver))}",
            ]
        )
        if key == "node" and "npm" in caches:
            lines.append("          cache: ${{ hashFiles('package-lock.json') != '' && 'npm' || '' }}")
        elif key == "go":
            lines.append("          cache: ${{ hashFiles('go.sum') != '' }}")
    return lines


def _render_guard_condition(guard_files: list[str]) -> str:
    if not guard_files:
        return "true"
    checks = [f'[ -f "{path}" ]' for path in guard_files]
    return " || ".join(checks)


def _render_pr_governance_job(pr_ticket_regex: str) -> list[str]:
    lines = [
        "  pr-governance:",
        '    name: "PR Ticket & Markdown Hygiene"',
        "    if: github.event_name == 'pull_request'",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - name: Checkout repository",
        "        uses: actions/checkout@v4",
        "      - name: Verify no machine-local markdown links",
        "        run: |",
        "          if grep -rnE '\\]\\(file:///' . --include='*.md' --exclude-dir=.git; then",
        "            echo 'Machine-local file:/// links are forbidden in committed markdown.'",
        "            exit 1",
        "          fi",
    ]
    if pr_ticket_regex:
        lines.extend(
            [
                "      - name: Verify PR references tracked ticket",
                "        env:",
                "          PR_TITLE: ${{ github.event.pull_request.title }}",
                "          PR_BODY: ${{ github.event.pull_request.body }}",
                f"          TICKET_REGEX: {_yaml_quote(pr_ticket_regex)}",
                "        run: |",
                '          python3 -c "import os, re, sys; pat = os.environ.get(\'TICKET_REGEX\', \'\'); txt = os.environ.get(\'PR_TITLE\', \'\') + \'\\n\' + os.environ.get(\'PR_BODY\', \'\'); sys.exit(0 if not pat or re.search(pat, txt) else f\'PR title or body must reference a tracked ticket matching {pat}\')"',
            ]
        )
    return lines


def _render_ci_yml(ci_jobs: list[dict[str, Any]], pr_ticket_regex: str = "") -> str:
    lines = [
        "name: CI",
        "",
        "on:",
        "  push:",
        "    branches: [main]",
        "  pull_request:",
        "    branches: [main]",
        "  workflow_dispatch:",
        "",
        "permissions:",
        "  contents: read",
        "",
        "concurrency:",
        "  group: ${{ github.workflow }}-${{ github.ref }}",
        "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}",
        "",
        "jobs:",
    ]

    if not ci_jobs:
        lines.extend(
            [
                "  hygiene:",
                "    name: Repository Hygiene",
                "    runs-on: ubuntu-latest",
                "    steps:",
                "      - name: Checkout repository",
                "        uses: actions/checkout@v4",
                "      - name: Verify no machine-local markdown links",
                "        run: |",
                "          if grep -rnE '\\]\\(file:///' . --include='*.md' --exclude-dir=.git; then",
                "            echo 'Machine-local file:/// links are forbidden in committed markdown.'",
                "            exit 1",
                "          fi",
            ]
        )
        lines.extend(_render_pr_governance_job(pr_ticket_regex))
        return "\n".join(lines) + "\n"

    for job in ci_jobs:
        job_id = job["id"]
        job_name = job["name"]
        runtimes = job.get("runtimes") or {}
        caches = job.get("caches") or []
        guard_files = job.get("guard_files") or []
        steps = job.get("steps") or []

        lines.append(f"  {job_id}:")
        lines.append(f"    name: {_yaml_quote(job_name)}")
        lines.append("    runs-on: ubuntu-latest")
        lines.append("    steps:")
        lines.append("      - name: Checkout repository")
        lines.append("        uses: actions/checkout@v4")
        lines.extend(_render_runtime_steps(runtimes, caches))

        guard_cond = _render_guard_condition(guard_files)
        for step in steps:
            step_name = step["name"]
            step_run = step["run"]
            lines.append(f"      - name: {_yaml_quote(step_name)}")
            lines.append("        run: |")
            if guard_files:
                lines.append(f"          if {guard_cond}; then")
                lines.append(f"            {step_run}")
                lines.append("          else")
                lines.append(
                    f"            echo {_yaml_quote('No manifest found yet (' + ', '.join(guard_files) + '); skipping step on Day-0 harness.')}"
                )
                lines.append("          fi")
            else:
                lines.append(f"          {step_run}")

    lines.extend(_render_pr_governance_job(pr_ticket_regex))
    return "\n".join(lines) + "\n"


def _render_pr_template(context: dict[str, Any]) -> str:
    ticket_syntax = context.get("pr_ticket_syntax") or "Closes #<issue-number>"
    checklist_items = context.get("pr_checklist") or []

    base_items = [
        f"Linked to tracked ticket (`{ticket_syntax}`)",
        "Follows `AGENTS.md` and `.agents/skills/engineering-philosophy/SKILL.md` (**DRY**, **KISS**, **YAGNI**, **CAZZ**)",
        "Completed right-sized review gate (`.agents/skills/pr-quality-gate/SKILL.md`) with independent final PR approval",
    ]
    all_items = base_items + [item for item in checklist_items if item not in base_items]

    lines = [
        "## Summary",
        "<!-- Brief description of the changes introduced by this PR -->",
        "",
        f"Ticket: {ticket_syntax}",
        "",
        "## Changes",
        "- ",
        "",
        "## Verification & Quality Checklist",
    ]
    for item in all_items:
        lines.append(f"- [ ] {item}")
    return "\n".join(lines) + "\n"


def _render_dependabot(ecosystems: list[str]) -> str:
    lines = [
        "version: 2",
        "updates:",
    ]
    for eco in ecosystems:
        lines.extend(
            [
                f"  - package-ecosystem: {_yaml_quote(eco)}",
                '    directory: "/"',
                "    schedule:",
                '      interval: "weekly"',
                "    open-pull-requests-limit: 5",
            ]
        )
    return "\n".join(lines) + "\n"


def render_files(context: dict[str, Any]) -> dict[str, str]:
    ci_jobs = context.get("ci_jobs") or []
    ecosystems = context.get("dependabot_ecosystems") or ["github-actions"]
    pr_ticket_regex = str(context.get("pr_ticket_regex") or "")
    return {
        ".github/workflows/ci.yml": _render_ci_yml(ci_jobs, pr_ticket_regex),
        ".github/pull_request_template.md": _render_pr_template(context),
        ".github/dependabot.yml": _render_dependabot(ecosystems),
    }
