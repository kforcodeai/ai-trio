"""Plannotator routing, stale target rejection and reversible Herdr integration."""

import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
import uuid
from contextlib import chdir, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_trio import cli, cursor, herdr, review, sessions, setup
from ai_trio.project import ENGINES, ROLES, Project, Task, TrioError, read, write


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PATH": os.environ["PATH"],
                    "HOME": str(self.base),
                    "AI_TRIO_HOME": str(self.base / "local state"),
                    "HERDR_APP_HOME": str(self.base / "herdr"),
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
                clear=True,
            )
        )
        self.root = self.base / "demo's repo"
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.enterContext(chdir(self.root))
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=demo@example.org",
                "commit",
                "-qm",
                "test",
                "--allow-empty",
            ],
            check=True,
        )
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.task = Task(Project.discover(), "codex", "demo")
        self.ids = {r: str(uuid.uuid4()) for r in ROLES}
        self.task.save(self.ids)
        self.terms = {
            f"t{i}": {
                "created_ms": 99,
                "reported": True,
                "status": {"state": "idle"},
                "foreground": {
                    "name": "codex",
                    "pid": i + 20,
                    "argv": ["codex", "resume", self.ids[r]],
                },
            }
            for i, r in enumerate(ROLES)
        }
        self.enterContext(patch.object(herdr, "terminals", return_value=self.terms))
        self.enterContext(patch.object(sessions, "running", return_value=set(ROLES)))

    def test_terminal_selects_task_but_feedback_targets_planner(self):
        with patch.object(review, "overlay") as overlay:
            cli.run(["annotate", "reviewer", "--terminal", "t1", "--check"])
            self.assertIn(self.ids["reviewer"], self.out.getvalue())
            self.assertIn("Planner t0", self.out.getvalue())
            overlay.assert_not_called()
            for bad in ("remote/t1", "t99"):
                with self.assertRaises(TrioError):
                    cli.run(["review", "plan", "--terminal", bad, "--check"])
            other = Task(self.task.project, "codex", "other")
            other.save(self.ids)
            with self.assertRaises(TrioError):
                cli.run(["review", "plan", "--terminal", "t0", "--check"])

    def test_plan_evidence_and_cursor_reply_sources(self):
        for kind, role in (("plan", "planner"), ("evidence", "reviewer")):
            cli.run(["review", kind, "--task", "demo", "--check"])
            self.assertIn(self.ids[role], self.out.getvalue())
        document = self.base / "a plan.md"
        document.write_text("# Plan")
        cli.run(["review", "plan", "--task", "demo", "--file", str(document), "--check"])
        self.assertIn(str(document), self.out.getvalue())
        task = Task(self.task.project, "cursor", "demo")
        task.save(self.ids)
        with patch.object(review, "planner", return_value=("t3", {})):
            opts = ["annotate", "worker", "--task", "demo", "--cursor", "--check"]
            with self.assertRaisesRegex(TrioError, "No completed"):
                cli.run(opts)
            doc = task.scratch("worker") / f"cursor-{self.ids['worker']}.md"
            doc.parent.mkdir(parents=True)
            doc.write_text("worker reply")
            cli.run(opts)
            self.assertIn(str(doc), self.out.getvalue())

    def test_managed_diff_and_stale_binding(self):
        path = self.task.workspace()
        with self.assertRaises(TrioError):
            cli.run(["review", "bind", "--task", "demo", "--worktree", str(self.root)])
        cli.run(["review", "bind", "--task", "demo", "--worktree", str(path)])
        cli.run(["review", "diff", "--task", "demo", "--check"])
        self.assertIn(shlex.quote(str(path)), self.out.getvalue())
        self.task.save({**self.ids, "worker": str(uuid.uuid4())})
        with self.assertRaisesRegex(TrioError, "Stale worktree"):
            cli.run(["review", "diff", "--task", "demo", "--check"])

    def test_feedback_binds_process_and_refuses_blocked_planner(self):
        target = self.ids["planner"] + ":t0:20:worker"
        for state, pid in (("blocked", 20), ("idle", 21)):
            self.terms["t0"]["status"]["state"] = state
            self.terms["t0"]["foreground"]["pid"] = pid
            with (
                patch("sys.stdin", io.StringIO("notes")),
                patch("subprocess.run") as run,
                self.assertRaises(TrioError),
            ):
                review.feedback(self.task, target)
            run.assert_not_called()
        self.terms["t0"]["foreground"]["pid"] = 20
        with patch("sys.stdin", io.StringIO("notes")), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            review.feedback(self.task, target)
            args = run.call_args.args[0]
            self.assertEqual(args[:4], ["codex", "queue", "--thread", self.ids["planner"]])
            self.assertIn("no approval", args[-1])

    def test_engine_specific_feedback(self):
        for engine in ("claude", "cursor"):
            task = Task(self.task.project, engine, "demo")
            task.save(self.ids)
            target = self.ids["planner"] + ":t0:20:diff"
            with (
                patch.object(review, "planner", return_value=("t0", self.terms["t0"])),
                patch("sys.stdin", io.StringIO("note")),
                patch("subprocess.run") as run,
                patch.object(cursor, "deliver") as deliver,
            ):
                run.return_value.returncode = 0
                review.feedback(task, target)
                if engine == "cursor":
                    self.assertEqual(deliver.call_args.args[1:3], ("plannotator", "planner"))
                    run.assert_not_called()
                else:
                    self.assertEqual(
                        run.call_args.args[0][:5], ["hc", "send", "--if", "idle", "t0"]
                    )
                    deliver.assert_not_called()

    def test_callback_survives_special_characters(self):
        with (
            patch.object(review, "capture", return_value='{"address":"t99"}') as run,
            patch("subprocess.run") as show,
        ):
            show.return_value.returncode = 0
            review.overlay(
                self.task, "worker", ["review", "--pick", "dir"], "t0", 20, "plannotator-tui"
            )
            callback = next(
                x.split("=", 1)[1]
                for x in run.call_args.args
                if x.startswith("PLANNOTATOR_TUI_DELIVER_CMD=")
            )
            self.assertEqual(
                shlex.split(callback),
                herdr.internal(self.task, "_feedback", self.ids["planner"] + ":t0:20:worker"),
            )
            self.assertIn("--no-notify", run.call_args.args)

    def test_upgrade_keys_and_uninstall(self):
        keys = herdr.config() / "keys.json"
        original = {"global": {"cmd-t": "tab.new"}, "terminal": {"cmd-f": "terminal.search"}}
        write(keys, original)
        cli.run(["setup"])
        cli.run(["setup", "--reviews"])
        cli.run(["setup"])
        self.assertEqual(len(read(keys)["global"]), 7)
        for key, (_, kind, _) in setup.ACTIONS.items():
            self.assertEqual(read(keys)["global"]["cmd-ctrl-" + key], "mod.open:ai-trio-" + kind)
            folder = keys.parent / "mods" / ("ai-trio-" + kind)
            self.assertNotIn("__ARGV__", (folder / "main.js").read_text())
            self.assertEqual(read(folder / "mod.json")["palette"][0]["group"], "AI Trio")
        menu = read(keys.parent / "programs.json")["programs"]
        self.assertEqual(menu["ai-trio-portable-config"]["run"], ["ai-trio-launch", "menu"])
        self.assertEqual(
            {entry["run"][-1] for entry in menu.values()}, {"menu", *("--" + x for x in ENGINES)}
        )
        cli.run(["uninstall"])
        self.assertEqual(read(keys), original)
        self.assertFalse(list((keys.parent / "mods").glob("*/main.js")))

    def test_key_conflicts_stop_before_writing(self):
        keys = herdr.config() / "keys.json"
        existing = {"global": {"cmd-ctrl-p": "user.command"}}
        write(keys, existing)
        with self.assertRaisesRegex(TrioError, "binding"):
            cli.run(["setup", "--reviews"])
        self.assertEqual(read(keys), existing)
        self.assertFalse((keys.parent / "programs.json").exists())

    @unittest.skipUnless(shutil.which("plannotator-tui"), "optional Plannotator binary")
    def test_real_reply_lookup(self):
        for engine in ("codex", "claude"):
            task = Task(self.task.project, engine, "demo")
            task.save(self.ids)
            for role, uid in self.ids.items():
                if engine == "codex":
                    path = (
                        self.base
                        / ".codex/sessions/2026/01/01"
                        / f"rollout-2026-01-01T12-00-00-{uid}.jsonl"
                    )
                    data = {
                        "timestamp": "2026-01-01T12:00:00Z",
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "assistant",
                            "id": "m-" + uid,
                            "content": [{"type": "output_text", "text": role}],
                        },
                    }
                else:
                    path = self.base / ".claude/projects/demo" / (uid + ".jsonl")
                    data = {
                        "type": "assistant",
                        "isSidechain": False,
                        "uuid": str(uuid.uuid4()),
                        "sessionId": uid,
                        "message": {
                            "id": "m-" + uid,
                            "role": "assistant",
                            "content": [{"type": "text", "text": role}],
                        },
                    }
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data) + "\n")
                args = review.source_args(task, SimpleNamespace(kind=role))
                result = subprocess.run(
                    ["plannotator-tui", *args, "--print", "--pick", "1"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=True,
                )
                self.assertEqual(result.stdout.strip(), role)
