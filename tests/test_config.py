"""Role selection and routing without requiring signed-in model providers."""

import io
import itertools
import os
import tempfile
import unittest
import uuid
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from ai_trio import cli, config, cursor, herdr, relay, review, sessions
from ai_trio.project import ENGINES, ROLES, Project, Task, Team, TrioError, git, read, write


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.base),
                    "PATH": os.environ["PATH"],
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "AI_TRIO_HOME": str(self.base / "state"),
                },
                clear=True,
            )
        )
        self.root = self.base / "repo with spaces"
        self.root.mkdir()
        git(self.root, "init", "-q")
        git(
            self.root,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "init",
            "--allow-empty",
        )
        sub = self.root / "src"
        sub.mkdir()
        self.enterContext(chdir(sub))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.project = Project.discover()
        self.file = self.root / ".ai-trio.toml"
        self.team = Team("cursor", "codex", "claude")
        self.ids = {r: str(uuid.uuid4()) for r in ROLES}

    def example(self):
        cli.run(["init"])
        task = config.select(self.project, "login")
        task.save(self.ids)
        return task

    def test_help_and_init_never_launch_sessions(self):
        with (
            patch.object(herdr, "start") as start,
            patch.object(sessions, "prepare") as prepare,
            patch.object(cursor, "check_login") as login,
        ):
            for args in (["--help"], ["init", "--help"], ["config", "-h"]):
                with self.assertRaises(SystemExit) as result:
                    cli.run(args)
                self.assertEqual(result.exception.code, 0)
            help_text = self.output.getvalue()
            for key in (
                "ai-trio init --global",
                "ai-trio config",
                "ai-trio doctor",
                "without opening tabs",
                *config.EXAMPLE.splitlines(),
            ):
                self.assertIn(key, help_text)
            self.assertFalse(self.file.exists())
            cli.run(["init"])
            self.assertEqual(self.file.read_text(), config.EXAMPLE)
            cli.run(["config"])
            self.assertFalse(self.project.folder.exists())
            start.assert_not_called()
            prepare.assert_not_called()
            login.assert_not_called()

    def test_init_outside_git_explains_personal_config_without_creating_one(self):
        with chdir(self.base), self.assertRaisesRegex(TrioError, "ai-trio init --global"):
            cli.run(["init"])
        self.assertFalse(config.user_file().exists())
        self.assertFalse((self.base / ".ai-trio.toml").exists())

    def test_doctor_warns_about_an_older_launcher_without_running_it(self):
        installed = self.base / "current bin"
        old = self.base / "previous bin"
        installed.mkdir()
        old.mkdir()
        for name in ("ai-trio", "ai-trio-launch"):
            file = installed / name
            file.touch(mode=0o755)
        shadow = old / "ai-trio"
        shadow.write_text('#!/bin/sh\ntouch "$HOME/started"\n')
        shadow.chmod(0o755)
        with (
            patch("sys.executable", str(installed / "python")),
            patch.dict(
                os.environ, PATH=os.pathsep.join([str(old), str(installed), os.environ["PATH"]])
            ),
            redirect_stderr(io.StringIO()) as warning,
        ):
            cli.check_launchers()
            self.assertIn(str(shadow), warning.getvalue())
            self.assertIn(str(installed / "ai-trio"), warning.getvalue())
            self.assertNotIn("ai-trio-launch", warning.getvalue())
            self.assertFalse((self.base / "started").exists())
            shadow.unlink()
            shadow.symlink_to(installed / "ai-trio")
            with redirect_stderr(io.StringIO()) as clean:
                cli.check_launchers()
            self.assertEqual(clean.getvalue(), "")

    def test_init_and_config_precedence(self):
        self.assertEqual(config.load(), (Team.single("codex"), None))
        with chdir(self.base):
            cli.run(["init", "--global"])
            self.assertEqual(config.load(), (self.team, config.user_file()))
        config.user_file().write_text(config.EXAMPLE.replace("cursor", "claude"))
        self.assertEqual(config.load()[0].planner, "claude")
        cli.run(["init"])
        self.assertEqual(config.load(), (self.team, self.file))
        self.file.write_text('planner="cursor-agent"\nworker="codex"\nreviewer="Claude Code"\n')
        with self.assertRaisesRegex(TrioError, "already exists"):
            cli.run(["init"])
        self.assertIn("cursor-agent", self.file.read_text())
        cli.run(["config"])
        self.assertIn('reviewer = "claude"', self.output.getvalue())
        with patch.object(cli, "check_tools") as check:
            cli.run(["doctor"])
            check.assert_called_once_with(self.team)
        self.assertEqual(config.select(self.project, "once", "claude").team, Team.single("claude"))
        self.assertFalse(self.project.folder.exists())

    def test_invalid_files_fail_before_side_effects(self):
        with patch.object(herdr, "start") as start:
            for bad in (
                "planner = ",
                'planner="cursor"',
                config.EXAMPLE + 'command="exec"\n',
                config.EXAMPLE.replace("codex", "codex --full-access"),
                config.EXAMPLE.replace("reviewer", "reviwier"),
                config.EXAMPLE.replace('"cursor"', "false"),
            ):
                with self.subTest(bad=bad), self.assertRaisesRegex(TrioError, "ai-trio.toml"):
                    self.file.write_text(bad)
                    cli.run(["login"])
            self.file.unlink()
            self.file.symlink_to(self.root / "missing")
            with self.assertRaisesRegex(TrioError, "regular file"):
                cli.run(["config"])
            self.assertEqual(
                config.select(self.project, "demo", "codex").team, Team.single("codex")
            )
            start.assert_not_called()
        self.assertFalse(self.project.folder.exists())

    def test_saved_assignments_survive_edits_and_own_worker_workspace(self):
        task = self.example()
        self.file.write_text('planner="claude"\nworker="cursor"\nreviewer="codex"\n')
        self.assertEqual(config.select(self.project, "login"), task)
        self.assertEqual(config.select(self.project, "next").engine, "cursor")
        self.assertEqual(read(task.path)["agents"], self.team._asdict())
        self.assertEqual(task.workspace(), task.worktree)
        self.assertIn("codex/worktrees/login", str(task.worktree))
        with self.assertRaisesRegex(TrioError, "mixed team"):
            config.select(self.project, "login", "codex")
        self.file.unlink()
        cli.run(["status", "login"])
        self.assertIn(self.team.summary(), self.output.getvalue())
        with (
            patch.object(cli.shutil, "which", return_value="ok"),
            patch.object(cursor, "check_login") as login,
            patch.object(herdr, "start"),
            patch.object(herdr, "open_roles") as launch,
            patch.object(sessions, "prepare"),
        ):
            cli.run(["repair", "login"])
            login.assert_called_once_with(task, menu=False)
            launch.assert_called_once_with(task, False)

    def test_existing_solo_trio_is_not_reassigned(self):
        task = Task(self.project, "codex", "login")
        task.save(self.ids)
        cli.run(["init"])
        with self.assertRaisesRegex(TrioError, "new name"):
            config.select(self.project, "login")
        self.assertEqual(config.select(self.project, "login", "codex"), task)
        self.assertEqual(task.data(), self.ids)

    def test_aiws_follows_worker_and_respects_explicit_tool(self):
        self.file.write_text('planner="codex"\nworker="claude"\nreviewer="cursor"\n')
        cli.run(["ws", "new", "fix"])
        task = config.select(self.project, "fix")
        self.assertTrue(task.worktree.exists())
        task.save(self.ids)
        self.assertEqual(task.workspace(), task.worktree)
        self.file.write_text(config.EXAMPLE)
        with redirect_stdout(io.StringIO()) as result:
            cli.run(["ws", "new", "fix"])
        self.assertEqual(result.getvalue().strip(), str(task.worktree))
        with redirect_stdout(io.StringIO()) as result:
            cli.run(["ws", "new", "different", "--tool", "cursor"])
        self.assertIn("cursor/worktrees/different", result.getvalue())

    def test_invalid_saved_assignments_are_rejected(self):
        task = self.example()
        saved = read(task.path)
        saved["agents"]["worker"] = "claude"
        write(task.path, saved)
        with self.assertRaises(TrioError):
            config.select(self.project, "login")
        with self.assertRaises(TrioError):
            task.data()

    def test_all_role_combinations_prepare_and_restore_their_own_histories(self):
        def respond(method, **params):
            if method == "thread/start":
                return {
                    "thread": {"id": str(uuid.uuid4())},
                    "reasoningEffort": params["config"]["model_reasoning_effort"],
                }
            if method == "thread/read":
                return {"thread": {"id": params["threadId"], "cwd": str(self.root)}}

        for i, agents in enumerate(itertools.product(ENGINES, repeat=3)):
            with self.subTest(team=agents), patch.object(sessions, "CodexClient") as client:
                api = client.return_value.__enter__.return_value
                api.call.side_effect = respond
                task = Task(self.project, agents[1], "test-" + str(i), Team(*agents))
                sessions.prepare(task)
                self.assertEqual(set(task.data()), {r for r in ROLES if task.agent(r) != "cursor"})
                task.runtime.mkdir(parents=True)
                for role in ROLES:
                    engine = task.agent(role)
                    if engine == "cursor":
                        acp = Mock()
                        acp.call.return_value = {"sessionId": str(uuid.uuid4())}
                        cursor.open_session(task, acp, role)
                    else:
                        self.assertEqual(sessions.arguments(task, role)[0], engine)
                    if task.mixed:
                        self.assertIn("ai-trio-launch send ROLE", sessions.instructions(task, role))
                ids = task.data()
                self.assertEqual(len(set(ids.values())), 3)
                self.assertEqual(Task(self.project, task.engine, task.name), task)
                sessions.prepare(task)
                self.assertEqual(task.data(), ids)
                reads = {
                    call.kwargs["threadId"]
                    for call in api.call.call_args_list
                    if call.args[0] == "thread/read"
                }
                self.assertEqual(reads, {ids[r] for r in ROLES if task.agent(r) == "codex"})
                self.assertEqual(client.called, "codex" in agents)

    def test_mixed_menu_uses_config_and_starts_peers_from_cursor_planner(self):
        cli.run(["init"])
        with (
            patch.dict(os.environ, HC_TERMINAL_ID="t0"),
            patch.object(cli.shutil, "which", return_value="ok"),
            patch.object(herdr, "positions", return_value={"t0": ("s", "tab", "p")}),
            patch.object(herdr, "start"),
            patch.object(herdr, "command"),
            patch.object(herdr, "start_peers") as peers,
            patch.object(cursor, "check_login") as login,
            patch.object(sessions, "launch") as launch,
            patch.object(sessions, "prepare"),
        ):
            cli.run(["menu"])
            task, role = launch.call_args.args
            self.assertEqual(task.team, self.team)
            self.assertEqual(role, "planner")
            login.assert_called_once_with(task, menu=True)
            peers.assert_not_called()
            launch.call_args.kwargs["on_ready"]()
            peers.assert_called_once_with(task, "t0")

    def test_missing_cli_is_reported_before_login_or_panes(self):
        cli.run(["init"])
        with (
            patch.object(cli.shutil, "which", side_effect=lambda e: e if e != "claude" else None),
            patch.object(cursor, "check_login") as login,
            patch.object(herdr, "start") as start,
            self.assertRaisesRegex(TrioError, "Missing claude"),
        ):
            cli.run(["login"])
        login.assert_not_called()
        start.assert_not_called()

    def test_identity_uses_role_cli_across_workspace_namespaces(self):
        task = self.example()
        for r, env in [
            ("planner", {"CURSOR_CONVERSATION_ID": self.ids["planner"]}),
            ("worker", {"CODEX_THREAD_ID": self.ids["worker"]}),
            ("reviewer", {"AI_TRIO_ENGINE": "claude", "AI_TRIO_ID": self.ids["reviewer"]}),
        ]:
            with patch.dict(os.environ, env):
                self.assertEqual(sessions.identify(self.project), (task, r))
        with patch.dict(os.environ, CODEX_THREAD_ID=self.ids["planner"]):
            self.assertIsNone(sessions.identify(self.project))
        with patch.dict(os.environ, CURSOR_CONFIG_DIR=str(self.base / "different")):
            profile = sessions.profile_key(task)
        internal = herdr.internal(task, "_open", "worker")
        self.assertNotEqual(profile, internal[-1])
        with self.assertRaisesRegex(TrioError, "profile changed"):
            cli.run([*internal[4:-1], profile])

    def test_mixed_handoffs_and_review_follow_target(self):
        task = self.example()
        terms = {
            "t1": {"foreground": {"pid": 11, "argv": ["python"]}},
            "t2": {
                "created_ms": 9,
                "foreground": {
                    "pid": 12,
                    "name": "codex",
                    "argv": ["codex", "resume", self.ids["worker"]],
                },
            },
            "t3": {
                "foreground": {"pid": 13, "argv": ["claude", "--session-id", self.ids["reviewer"]]},
                "reported": True,
                "status": {"state": "idle"},
            },
        }
        registry = [{"sessionId": self.ids["reviewer"], "pid": 13}]
        with (
            patch.object(sessions, "claude_registry", return_value=registry),
            patch.object(cursor, "processes", return_value={"planner": 11}),
            patch.object(sessions, "codex_open", side_effect=lambda uid: uid == self.ids["worker"]),
            patch.object(herdr, "terminals", return_value=terms),
            patch.object(sessions, "capture") as codex,
            patch.object(herdr, "capture") as hc,
        ):
            self.assertEqual(herdr.locate(task), dict(zip(ROLES, terms)))
            self.assertEqual(sessions.running(task), set(ROLES))
            relay.submit(task, "planner", "worker", "implement")
            self.assertEqual(
                codex.call_args.args[:4], ("codex", "queue", "--thread", self.ids["worker"])
            )
            relay.submit(task, "planner", "reviewer", "verify")
            self.assertEqual(hc.call_args.args[:5], ("hc", "send", "--if", "idle", "t3"))
            terms["t3"]["status"]["state"] = "blocked"
            with self.assertRaisesRegex(TrioError, "idle"):
                relay.submit(task, "planner", "reviewer", "do not approve")
            hc.assert_called_once()
            relay.submit(task, "reviewer", "planner", "verified")
            box = task.scratch("planner") / "trio-inbox"
            self.assertEqual(read(next(box.glob("*.msg")))["pid"], 11)
            cli.run(["annotate", "reviewer", "--task", "login", "--check"])
            self.assertIn("--host claude", self.output.getvalue())
            self.assertIn("Planner t1 (cursor)", self.output.getvalue())
            with patch("sys.stdin", io.StringIO("test note")):
                review.feedback(task, self.ids["planner"] + ":t1:11:reviewer")
            self.assertEqual(
                {read(p)["source"] for p in box.glob("*.msg")}, {"plannotator", "reviewer"}
            )
