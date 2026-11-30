#!/usr/bin/env python3
"""Automated tests for lifecycle quality gates, markdown tracker, and live migration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGY_INIT = REPO_ROOT / "agy-init"
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import agy_init  # noqa: E402


def _git_init(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)


def _run_hook(script: Path, payload: dict, *, cwd: Path, env: dict[str, str] | None = None) -> dict:
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=cwd,
        input=json.dumps(payload),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


class TestQualityAndTracking(unittest.TestCase):
    def test_core_and_repo_hooks_stay_identical(self) -> None:
        for script_name in agy_init.CORE_HOOK_SCRIPTS:
            core_file = REPO_ROOT / "core" / "hooks" / script_name
            repo_file = REPO_ROOT / ".agents" / "hooks" / script_name
            self.assertTrue(core_file.is_file(), f"Missing {core_file}")
            self.assertTrue(repo_file.is_file(), f"Missing {repo_file}")
            self.assertEqual(
                core_file.read_text(encoding="utf-8"),
                repo_file.read_text(encoding="utf-8"),
                f"{repo_file} drifted from {core_file}",
            )

    def test_markdown_default_tracker_and_cli_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = (Path(tmp) / "md-default").resolve()
            repo.mkdir()
            _git_init(repo)

            proc = subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "Markdown First",
                    "--backend",
                    "python-fastapi",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

            manifest = json.loads((repo / ".agy-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["selected_modules"]["issue-tracker"], ["markdown"])
            self.assertIn("tracker-markdown", manifest["active_skills"])
            self.assertIn(".agents/.state/", (repo / ".gitignore").read_text(encoding="utf-8"))

            qg = json.loads((repo / ".agents" / "hooks" / "quality_gate.json").read_text(encoding="utf-8"))
            self.assertEqual(qg["tracker"]["id"], "markdown")
            self.assertEqual(qg["stop_gate"]["max_auto_fix_attempts"], 3)
            self.assertTrue(any(c["id"] == "python-fast-quality" for c in qg["post_dev_checks"]))

            tracker = repo / ".agents" / "hooks" / "tracker_cli.py"
            created = subprocess.run(
                [sys.executable, str(tracker), "create", "--title", "Add health endpoint", "--json"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
            )
            t1 = json.loads(created.stdout)
            self.assertEqual(t1["id"], "TASK-001")
            self.assertTrue(Path(t1["path"]).is_file())

            listing = subprocess.run(
                [sys.executable, str(tracker), "list", "--json"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(len(json.loads(listing.stdout)), 1)

            subprocess.run(
                [
                    sys.executable,
                    str(tracker),
                    "update",
                    "TASK-001",
                    "--status",
                    "done",
                    "--doc-impact",
                    "none: internal endpoint",
                    "--note",
                    "Added health check.",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            shown = json.loads(
                subprocess.run(
                    [sys.executable, str(tracker), "show", "TASK-001", "--json"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertEqual(shown["status"], "done")
            self.assertEqual(shown["doc_impact"], "none: internal endpoint")
            self.assertGreaterEqual(len(shown["worklog_entries"]), 2)

    def test_session_start_pre_tool_post_tool_and_stop_gate_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = (Path(tmp) / "loop-repo").resolve()
            repo.mkdir()
            _git_init(repo)

            subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "Loop App",
                    "--backend",
                    "python-fastapi",
                    "--issue-tracker",
                    "markdown",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
            )
            # Replace python post_dev_checks with a deterministic fast check driven by pyproject.toml
            qg_path = repo / ".agents" / "hooks" / "quality_gate.json"
            qg = json.loads(qg_path.read_text(encoding="utf-8"))
            qg["post_dev_checks"] = [
                {
                    "id": "unit-check",
                    "name": "Fast Unit Check",
                    "guard_files": ["pyproject.toml"],
                    "extensions": [".py"],
                    "timeout": 15,
                    "commands": ["python3 app.py"],
                }
            ]
            qg_path.write_text(json.dumps(qg, indent=2) + "\n", encoding="utf-8")
            (repo / "pyproject.toml").write_text("[project]\nname='loop'\n", encoding="utf-8")

            env_main = dict(os.environ, ALLOW_MAIN_COMMIT="1")
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "chore: initial harness"],
                cwd=repo,
                env=env_main,
                check=True,
                capture_output=True,
            )

            session_hook = repo / ".agents" / "hooks" / "session_context.py"
            pre_hook = repo / ".agents" / "hooks" / "pre_tool_guard.py"
            post_hook = repo / ".agents" / "hooks" / "post_tool_tracker.py"
            stop_hook = repo / ".agents" / "hooks" / "post_turn_gate.py"
            tracker = repo / ".agents" / "hooks" / "tracker_cli.py"

            # 1. SessionStart on main warns about tracked branch requirement
            sess_main = _run_hook(session_hook, {"workspacePaths": [str(repo)], "cwd": str(repo)}, cwd=repo / ".agents")
            self.assertIn("injectSteps", sess_main)
            self.assertIn("branch=main", sess_main["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 2. Stop hook fast-exits on clean main workspace
            self.assertEqual(
                _run_hook(
                    stop_hook,
                    {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                ),
                {},
            )

            # 3. PreToolUse hard-denies editing app.py on main, allows creating tickets/TASK-001-*.md
            deny_main = _run_hook(
                pre_hook,
                {
                    "toolCall": {"name": "write_file", "args": {"Path": str(repo / "app.py"), "Content": "print(1)\n"}},
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertEqual(deny_main["decision"], "deny")

            allow_ticket = _run_hook(
                pre_hook,
                {
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": str(repo / "tickets" / "TASK-001-init.md"), "Content": "# T\n"},
                    },
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertEqual(allow_ticket["decision"], "allow")

            # Emergency env override allows untracked edit
            self.assertEqual(
                _run_hook(
                    pre_hook,
                    {
                        "toolCall": {"name": "write_file", "args": {"Path": str(repo / "app.py"), "Content": "print(1)\n"}},
                        "workspacePaths": [str(repo)],
                        "cwd": str(repo),
                    },
                    cwd=repo / ".agents",
                    env=dict(os.environ, AGY_ALLOW_UNTRACKED_EDIT="1"),
                )["decision"],
                "allow",
            )

            # 4. Checkout branch referencing TASK-001 before ticket exists -> PreToolUse denies until ticket file exists
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature/TASK-001-app"], check=True, capture_output=True)
            deny_missing_ticket = _run_hook(
                pre_hook,
                {
                    "toolCall": {"name": "write_file", "args": {"Path": str(repo / "app.py"), "Content": "print(1)\n"}},
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertEqual(deny_missing_ticket["decision"], "deny")

            # Create ticket -> now PreToolUse allows app.py edit & SessionStart shows ticket
            subprocess.run(
                [sys.executable, str(tracker), "create", "--title", "Add app entrypoint"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            self.assertEqual(
                _run_hook(
                    pre_hook,
                    {
                        "toolCall": {"name": "write_file", "args": {"Path": str(repo / "app.py"), "Content": "print(1)\n"}},
                        "workspacePaths": [str(repo)],
                        "cwd": str(repo),
                    },
                    cwd=repo / ".agents",
                )["decision"],
                "allow",
            )
            sess_feat = _run_hook(session_hook, {"workspacePaths": [str(repo)], "cwd": str(repo)}, cwd=repo / ".agents")
            self.assertIn("ticket=TASK-001", sess_feat["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 5. Dirty source file with failing check -> Stop returns continue
            (repo / "app.py").write_text("import sys; sys.exit(2)\n", encoding="utf-8")
            stop_fail_check = _run_hook(
                stop_hook,
                {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                cwd=repo / ".agents",
            )
            self.assertEqual(stop_fail_check["decision"], "continue")
            self.assertIn("Fast Unit Check", stop_fail_check["reason"])

            # 6. Fix app.py, leave doc_impact=pending -> Stop demands doc_impact
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            stop_need_doc = _run_hook(
                stop_hook,
                {"terminationReason": "NO_TOOL_CALL", "executionNum": 1, "workspacePaths": [str(repo)], "cwd": str(repo)},
                cwd=repo / ".agents",
            )
            self.assertEqual(stop_need_doc["decision"], "continue")
            self.assertIn("Documentation impact", stop_need_doc["reason"])

            # 7. Cap at executionNum=3 -> allows stop cleanly
            self.assertEqual(
                _run_hook(
                    stop_hook,
                    {"terminationReason": "NO_TOOL_CALL", "executionNum": 3, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                ),
                {},
            )

            # 8. PostToolUse records receipt and tracker update satisfies Stop gate
            post_out = _run_hook(
                post_hook,
                {
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": str(repo / "tickets" / "TASK-001-add-app-entrypoint.md")},
                    },
                    "stepIdx": 10,
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertEqual(post_out, {})
            self.assertTrue((repo / ".agents" / ".state" / "sync-feature_TASK-001-app.json").is_file())

            subprocess.run(
                [
                    sys.executable,
                    str(tracker),
                    "update",
                    "TASK-001",
                    "--doc-impact",
                    "none: internal entrypoint script",
                    "--note",
                    "Implemented app.py.",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            self.assertEqual(
                _run_hook(
                    stop_hook,
                    {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                ),
                {},
            )

            # Commit everything cleanly (verifies pre-commit and commit-msg pass)
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
            commit_res = subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "feat(TASK-001): add app entrypoint"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(commit_res.returncode, 0, msg=commit_res.stderr + commit_res.stdout)

            # Clean branch with already-passed fingerprint fast-exits {}
            self.assertEqual(
                _run_hook(
                    stop_hook,
                    {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                ),
                {},
            )

    def test_external_tracker_post_tool_receipt_and_stop_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = (Path(tmp) / "ext-repo").resolve()
            repo.mkdir()
            _git_init(repo)

            subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "Ext App",
                    "--backend",
                    "python-fastapi",
                    "--issue-tracker",
                    "jira",
                    "--jira-key",
                    "ORD",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "chore(ORD-1): init"],
                cwd=repo,
                env=dict(os.environ, ALLOW_MAIN_COMMIT="1"),
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature/ORD-42-orders"], check=True, capture_output=True)

            pre_hook = repo / ".agents" / "hooks" / "pre_tool_guard.py"
            post_hook = repo / ".agents" / "hooks" / "post_tool_tracker.py"
            stop_hook = repo / ".agents" / "hooks" / "post_turn_gate.py"
            tracker = repo / ".agents" / "hooks" / "tracker_cli.py"

            self.assertEqual(
                _run_hook(
                    pre_hook,
                    {
                        "toolCall": {"name": "write_file", "args": {"Path": str(repo / "service.txt"), "Content": "ok\n"}},
                        "workspacePaths": [str(repo)],
                        "cwd": str(repo),
                    },
                    cwd=repo / ".agents",
                )["decision"],
                "allow",
            )
            (repo / "service.txt").write_text("ok\n", encoding="utf-8")

            # Without receipt -> Stop gate blocks
            blocked = _run_hook(
                stop_hook,
                {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                cwd=repo / ".agents",
            )
            self.assertEqual(blocked["decision"], "continue")
            self.assertIn("External tracker (jira) sync missing", blocked["reason"])

            # Errored PostToolUse must NOT record receipt
            _run_hook(
                post_hook,
                {
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "acli jira workitem comment ORD-42 -b hi"}},
                    "error": "exit status 1",
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertFalse((repo / ".agents" / ".state" / "sync-feature_ORD-42-orders.json").exists())

            # Successful MCP tracker update stamps receipt
            _run_hook(
                post_hook,
                {
                    "toolCall": {
                        "name": "call_mcp_tool",
                        "args": {"ServerName": "atlassian", "ToolName": "jira_add_comment"},
                    },
                    "workspacePaths": [str(repo)],
                    "cwd": str(repo),
                },
                cwd=repo / ".agents",
            )
            self.assertTrue((repo / ".agents" / ".state" / "sync-feature_ORD-42-orders.json").is_file())

            # Record doc_impact via tracker_cli.py sync -> Stop gate passes
            subprocess.run(
                [sys.executable, str(tracker), "sync", "--ticket", "ORD-42", "--doc-impact", "none: internal service"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            self.assertEqual(
                _run_hook(
                    stop_hook,
                    {"terminationReason": "NO_TOOL_CALL", "executionNum": 0, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                ),
                {},
            )

    def test_migrate_markdown_to_github_and_jira_with_cazz_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Pruned repo scenario (no agy-init binary inside repo)
            repo = (tmp_path / "grad-repo").resolve()
            repo.mkdir()
            _git_init(repo)

            subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "Grad App",
                    "--backend",
                    "python-fastapi",
                    "--issue-tracker",
                    "markdown",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
            )
            tracker = repo / ".agents" / "hooks" / "tracker_cli.py"
            subprocess.run(
                [sys.executable, str(tracker), "create", "--title", "Completed setup", "--status", "done"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(tracker), "create", "--title", "Active API feature", "--status", "in_progress"],
                cwd=repo,
                check=True,
                capture_output=True,
            )

            # Dry-run lists both tickets without modifying disk
            dry = json.loads(
                subprocess.run(
                    [sys.executable, str(tracker), "migrate", "--to", "github-issues", "--dry-run"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertEqual([t["id"] for t in dry["tickets"]], ["TASK-001", "TASK-002"])
            self.assertTrue((repo / "tickets").is_dir())

            # Stub gh CLI on PATH
            fake_bin = tmp_path / "bin"
            fake_bin.mkdir()
            gh_log = tmp_path / "gh_calls.log"
            gh_stub = fake_bin / "gh"
            gh_stub.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                f"log = {str(gh_log)!r}\n"
                "with open(log, 'a') as fh: fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "args = sys.argv[1:]\n"
                "if args[:2] == ['label', 'list']:\n"
                "    print(json.dumps([{'name': 'enhancement'}]))\n"
                "elif args[:2] == ['issue', 'create']:\n"
                "    cnt_file = log + '.cnt'\n"
                "    n = int(open(cnt_file).read()) + 1 if os.path.exists(cnt_file) else 1\n"
                "    open(cnt_file, 'w').write(str(n))\n"
                "    print(f'https://github.com/org/repo/issues/{n}')\n",
                encoding="utf-8",
            )
            gh_stub.chmod(0o755)
            stub_env = dict(os.environ, PATH=f"{fake_bin}:{os.environ.get('PATH', '')}")

            mig = json.loads(
                subprocess.run(
                    [sys.executable, str(tracker), "migrate", "--to", "github-issues", "--yes"],
                    cwd=repo,
                    env=stub_env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertEqual(mig["migrated"], {"TASK-001": "#1", "TASK-002": "#2"})
            self.assertEqual(mig["closed"], ["#1"])
            self.assertEqual(mig["open"], ["#2"])
            self.assertFalse((repo / "tickets").exists())

            calls = [json.loads(line) for line in gh_log.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(c[:3] == ["issue", "close", "1"] for c in calls))
            self.assertFalse(any(c[:3] == ["issue", "close", "2"] for c in calls))

            manifest = json.loads((repo / ".agy-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["selected_modules"]["issue-tracker"], ["github-issues"])
            self.assertIn("tracker-github-issues", manifest["active_skills"])
            self.assertNotIn("tracker-markdown", manifest["active_skills"])

            qg = json.loads((repo / ".agents" / "hooks" / "quality_gate.json").read_text(encoding="utf-8"))
            self.assertEqual(qg["tracker"]["id"], "github-issues")
            cm = json.loads((repo / ".githooks" / "commit-msg.json").read_text(encoding="utf-8"))
            self.assertEqual(cm["ticket_required_types"], ["feat", "fix", "refactor"])

            # Jira export-only + mapping-file migration via agy-init binary
            jira_repo = (tmp_path / "jira-repo").resolve()
            jira_repo.mkdir()
            _git_init(jira_repo)
            subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "Jira Grad",
                    "--backend",
                    "python-fastapi",
                    "--issue-tracker",
                    "markdown",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(jira_repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
            )
            j_tracker = jira_repo / ".agents" / "hooks" / "tracker_cli.py"
            subprocess.run(
                [sys.executable, str(j_tracker), "create", "--title", "Order schema"],
                cwd=jira_repo,
                check=True,
                capture_output=True,
            )
            export_file = tmp_path / "export.json"
            subprocess.run(
                [sys.executable, str(j_tracker), "migrate", "--to", "jira", "--jira-key", "ORD", "--export-only", str(export_file)],
                cwd=jira_repo,
                check=True,
                capture_output=True,
            )
            self.assertEqual(json.loads(export_file.read_text(encoding="utf-8"))["tickets"][0]["id"], "TASK-001")

            map_file = tmp_path / "mapping.json"
            map_file.write_text(json.dumps({"TASK-001": "ORD-10"}), encoding="utf-8")

            # If agy-init re-init fails, tickets/ must be preserved on disk
            bad_init = tmp_path / "bad-agy-init"
            bad_init.write_text("#!/usr/bin/env bash\necho 'simulated init failure' >&2\nexit 1\n", encoding="utf-8")
            bad_init.chmod(0o755)
            fail_mig = subprocess.run(
                [
                    sys.executable,
                    str(j_tracker),
                    "migrate",
                    "--to",
                    "jira",
                    "--jira-key",
                    "ORD",
                    "--mapping-file",
                    str(map_file),
                    "--agy-init",
                    str(bad_init),
                    "--yes",
                ],
                cwd=jira_repo,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(fail_mig.returncode, 0)
            self.assertTrue((jira_repo / "tickets").is_dir())

            j_mig = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(j_tracker),
                        "migrate",
                        "--to",
                        "jira",
                        "--jira-key",
                        "ORD",
                        "--mapping-file",
                        str(map_file),
                        "--agy-init",
                        str(AGY_INIT),
                        "--yes",
                    ],
                    cwd=jira_repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
            )
            self.assertTrue(j_mig["reinitialized_via_agy_init"])
            self.assertFalse((jira_repo / "tickets").exists())
            self.assertTrue((jira_repo / ".agents" / "skills" / "tracker-jira" / "SKILL.md").is_file())
            self.assertFalse((jira_repo / ".agents" / "skills" / "tracker-markdown").exists())

    def test_pr_governance_and_stack_pre_push_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for hosting, expected_path, token in (
                ("github", ".github/workflows/ci.yml", "pr-governance:"),
                ("gitlab", ".gitlab-ci.yml", "mr-governance:"),
                ("bitbucket", "bitbucket-pipelines.yml", "PR Hygiene & Markdown Check"),
            ):
                out = Path(tmp) / f"gov-{hosting}"
                subprocess.run(
                    [
                        str(AGY_INIT),
                        "--project-name",
                        "Gov App",
                        "--backend",
                        "java-spring",
                        "--issue-tracker",
                        "markdown",
                        "--git-hosting",
                        hosting,
                        "--output-dir",
                        str(out),
                        "--yes",
                    ],
                    cwd=REPO_ROOT,
                    check=True,
                    capture_output=True,
                )
                ci_text = (out / expected_path).read_text(encoding="utf-8")
                self.assertIn(token, ci_text)
                self.assertTrue((out / ".githooks" / "pre-commit.d" / "30-java-check.sh").is_file())
                self.assertTrue((out / ".githooks" / "pre-push.d" / "30-java-test.sh").is_file())

    def test_tickets_dir_traversal_and_symlink_rejection(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "core" / "hooks"))
        import tracker_cli  # noqa: E402

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = (tmp_path / "ws").resolve()
            ws.mkdir()
            (ws / "keep.txt").write_text("safe\n", encoding="utf-8")
            outside = (tmp_path / "outside").resolve()
            outside.mkdir()
            (outside / "secret.txt").write_text("keep\n", encoding="utf-8")
            (ws / "sym_tickets").symlink_to(outside)

            for bad_dir in ("", ".", "..", "../outside", "/tmp/abs_tickets", "sym_tickets", "nested/../tickets"):
                with self.subTest(bad_dir=bad_dir):
                    for subcmd in (
                        ["create", "--title", "Bad", "--dir", bad_dir],
                        ["list", "--dir", bad_dir],
                        ["migrate", "--to", "github-issues", "--dir", bad_dir, "--dry-run"],
                    ):
                        res = subprocess.run(
                            [sys.executable, str(REPO_ROOT / "core" / "hooks" / "tracker_cli.py"), "--workspace", str(ws), *subcmd],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertNotEqual(res.returncode, 0, msg=f"Expected failure for {subcmd}")

                    with self.assertRaises(ValueError):
                        tracker_cli.resolve_tickets_dir(ws, bad_dir)

            self.assertEqual((ws / "keep.txt").read_text(encoding="utf-8"), "safe\n")
            self.assertEqual((outside / "secret.txt").read_text(encoding="utf-8"), "keep\n")

    def test_yaml_frontmatter_roundtrip_and_custom_section_preservation(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "core" / "hooks"))
        import tracker_cli  # noqa: E402

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tricky_title = 'Fix "auth" \\ path\\to\\file\nstatus: done'
            created = tracker_cli.create_ticket(
                ws,
                title=tricky_title,
                milestone='v2: "alpha"',
                status="in_progress",
            )
            self.assertEqual(created["id"], "TASK-001")
            self.assertEqual(created["title"], tricky_title)
            self.assertEqual(created["status"], "in_progress")
            self.assertEqual(created["milestone"], 'v2: "alpha"')

            # Inject custom sections and an extra frontmatter key, then update via tracker_cli
            tpath = Path(created["path"])
            original = tpath.read_text(encoding="utf-8")
            patched = original.replace(
                "---\n\n## Summary",
                "owner: alice\n---\n\n## Summary",
                1,
            ).replace(
                "## Agent Worklog",
                "## Design Notes\nKeep token TTL short.\n\n## Verification\nRun pytest.\n\n## Agent Worklog",
                1,
            )
            tpath.write_text(patched, encoding="utf-8")

            updated = tracker_cli.update_ticket(
                ws,
                "TASK-001",
                status="done",
                doc_impact='updated: docs/README.md\nstatus: open',
                note='Verified "auth" fix.',
            )
            self.assertEqual(updated["title"], tricky_title)
            self.assertEqual(updated["status"], "done")
            self.assertEqual(updated["doc_impact"], "updated: docs/README.md\nstatus: open")
            self.assertEqual(updated["owner"], "alice")
            self.assertEqual(
                updated["extra_sections"],
                [("Design Notes", "Keep token TTL short."), ("Verification", "Run pytest.")],
            )
            rendered = tpath.read_text(encoding="utf-8")
            self.assertLess(rendered.index("## Design Notes"), rendered.index("## Verification"))
            self.assertLess(rendered.index("## Verification"), rendered.index("## Agent Worklog"))

    def test_post_tool_github_mcp_filter_and_branch_ticket_priority(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "core" / "hooks"))
        import tracker_cli  # noqa: E402

        # Explicit issue-<id> takes priority over incidental numbers
        gh_cfg = {"id": "github-issues", "branch_ticket_regex": r"(?:^|[/_-])((?:issue-)?[0-9]+)(?:[/_-]|$)"}
        self.assertEqual(tracker_cli.extract_branch_ticket("feature/2026-issue-15-fix", gh_cfg), "#15")
        self.assertEqual(tracker_cli.extract_branch_ticket("feat/42-data-harness", gh_cfg), "#42")

        with tempfile.TemporaryDirectory() as tmp:
            repo = (Path(tmp) / "gh-mcp").resolve()
            repo.mkdir()
            _git_init(repo)
            subprocess.run(
                [
                    str(AGY_INIT),
                    "--project-name",
                    "GH MCP",
                    "--backend",
                    "python-fastapi",
                    "--issue-tracker",
                    "github-issues",
                    "--git-hosting",
                    "github",
                    "--output-dir",
                    str(repo),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature/2026-issue-15-fix"], check=True, capture_output=True)

            post_hook = repo / ".agents" / "hooks" / "post_tool_tracker.py"
            receipt = repo / ".agents" / ".state" / "sync-feature_2026-issue-15-fix.json"

            # Non-issue GitHub MCP calls must NOT record a tracker receipt
            for non_issue_tool in ("create_branch", "create_pull_request", "update_pull_request"):
                _run_hook(
                    post_hook,
                    {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "github", "ToolName": non_issue_tool}}, "workspacePaths": [str(repo)], "cwd": str(repo)},
                    cwd=repo / ".agents",
                )
                self.assertFalse(receipt.exists(), msg=f"{non_issue_tool} should not stamp tracker receipt")

            # GitHub issue MCP mutation DOES record a receipt
            _run_hook(
                post_hook,
                {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "github", "ToolName": "add_issue_comment"}}, "workspacePaths": [str(repo)], "cwd": str(repo)},
                cwd=repo / ".agents",
            )
            self.assertTrue(receipt.is_file())
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["ticket_id"], "#15")


if __name__ == "__main__":
    unittest.main()
