"""Hermetic tests. No Herdr instance, model login or network required."""

import io
import os
import subprocess
import tempfile
import unittest
import uuid
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ai_trio import cli, herdr, relay, sessions, setup
from ai_trio.project import ROLES, Project, Task, TrioError, read, write


def ids():
    return {r: str(uuid.uuid4()) for r in ROLES}


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(self.tmp).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PATH": os.environ["PATH"],
                    "HOME": str(self.base),
                    "AI_TRIO_HOME": str(self.base / "state"),
                    "HERDR_APP_HOME": str(self.base / "herdr"),
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
                clear=True,
            )
        )
        self.root = self.repo("example checkout")
        self.enterContext(chdir(self.root))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.project = Project.discover()
        self.task = Task(self.project, "codex", "example")

    def repo(self, name):
        root = self.base / name
        root.mkdir()
        for command in (
            ["init", "-q"],
            [
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "Fixture",
            ],
        ):
            subprocess.run(["git", *command], cwd=root, check=True)
        return root

    def test_nested_checkout_discovery(self):
        sub = self.root / "nested"
        sub.mkdir()
        self.assertEqual(Project.discover(sub), self.project)
        with self.assertRaises(TrioError):
            Project.discover(self.base)

    def test_trio_effort_for_every_role(self):
        claude = Task(self.project, "claude", "effort")
        claude.save(ids())
        self.task.save(ids())
        for role in ROLES:
            effort = "xhigh" if role == "planner" else "high"
            args = sessions.arguments(self.task, role)
            self.assertIn(f'model_reasoning_effort="{effort}"', args)
            self.assertIn(f'plan_mode_reasoning_effort="{effort}"', args)
            args = sessions.arguments(claude, role)
            self.assertIn("--session-id", args)
            self.assertEqual(args[args.index("--effort") + 1], effort)
            history = self.base / ".claude/projects/test" / (claude.data()[role] + ".jsonl")
            history.parent.mkdir(parents=True, exist_ok=True)
            history.write_text("{}")
            args = sessions.arguments(claude, role)
            self.assertIn("--resume", args)
            self.assertEqual(args[args.index("--effort") + 1], effort)

    def test_new_codex_threads_select_role_effort(self):
        starts = {}

        def respond(method, **params):
            if method == "thread/start":
                uid = str(uuid.uuid4())
                starts[uid] = params["config"]
                return {
                    "thread": {"id": uid},
                    "reasoningEffort": params["config"]["model_reasoning_effort"],
                }

        with patch.object(sessions, "CodexClient") as client:
            client.return_value.__enter__.return_value.call.side_effect = respond
            sessions.prepare(self.task)
        self.assertEqual(len(starts), 3)
        for role, uid in self.task.data().items():
            expected = "xhigh" if role == "planner" else "high"
            self.assertEqual(starts[uid]["model_reasoning_effort"], expected)
            self.assertEqual(starts[uid]["plan_mode_reasoning_effort"], expected)

    def test_permissions_are_local(self):
        self.task.save(ids())
        write(self.root / "trust.json", {"root": str(self.root), "full_access": True})
        self.assertFalse(self.project.full)
        self.assertIn("workspace-write", sessions.arguments(self.task, "planner"))
        cli.run(["trust", "--full-access"])
        self.assertTrue(self.project.full)
        for role in ROLES:
            args = sessions.arguments(self.task, role)
            self.assertEqual(args[args.index("--sandbox") + 1], "danger-full-access")
            self.assertEqual(args[args.index("--ask-for-approval") + 1], "never")
        other = Project.discover(self.repo("other"))
        self.assertFalse(other.full)
        self.assertNotEqual(self.task.prefix, Task(other, "codex", "example").prefix)
        cli.run(["trust", "--standard"])
        self.assertFalse(self.project.full)

    def test_agent_cannot_change_trust(self):
        os.environ["CODEX_THREAD_ID"] = str(uuid.uuid4())
        with self.assertRaises(TrioError):
            cli.run(["trust", "--full-access"])
        self.assertFalse(self.project.full)

    def test_bad_names_and_ids_fail_closed(self):
        for name in ("", "../x", "a/b", "-test", "x;whoami", "a b", "a" * 49):
            with self.assertRaises(TrioError):
                Task(self.project, "codex", name)
        self.task.save(dict.fromkeys(ROLES, str(uuid.uuid4())))
        with self.assertRaises(TrioError):
            self.task.data()

    def test_worktree_is_reused_without_resetting_changes(self):
        self.task.save(ids())
        path = self.task.workspace()
        (path / "keep").write_text("important")
        self.assertEqual(self.task.workspace(), path)
        self.assertEqual((path / "keep").read_text(), "important")
        self.assertFalse((self.root / "keep").exists())
        self.assertTrue((path / ".git").is_file())

    def test_conflicting_worktree_target(self):
        self.task.save(ids())
        self.task.worktree.mkdir(parents=True)
        with self.assertRaises(TrioError):
            self.task.workspace()

    def test_engine_namespaces_and_claude_resume(self):
        self.task.save(ids())
        agent = Task(self.project, "claude", self.task.name)
        with patch.object(sessions, "claude_registry", return_value=[]):
            sessions.prepare(agent)
            first = agent.data()
            sessions.prepare(agent)
        self.assertEqual(first, agent.data())
        self.assertTrue(set(first.values()).isdisjoint(self.task.data().values()))
        self.assertIn("--session-id", sessions.arguments(agent, "worker"))
        path = self.base / ".claude/projects/example" / (first["worker"] + ".jsonl")
        path.parent.mkdir(parents=True)
        path.write_text("{}\n")
        cli.run(["trust", "--full-access"])
        args = sessions.arguments(agent, "worker")
        self.assertEqual(args[1:3], ["--resume", first["worker"]])
        self.assertIn("bypassPermissions", args)

    def test_cli_sends_to_registered_uuid_only(self):
        self.project.set_full(True)
        data = ids()
        self.task.save(data)
        os.environ["CODEX_THREAD_ID"] = data["planner"]
        other = Task(self.project, "codex", "other")
        other.save(ids())
        with (
            patch.object(sessions, "running", return_value=set(ROLES)),
            patch.object(sessions, "capture") as send,
        ):
            with patch("sys.stdin", io.StringIO("please verify")):
                cli.run(["send", "worker"])
            args = send.call_args.args
            self.assertEqual(args[:4], ("codex", "queue", "--thread", data["worker"]))
            self.assertIn("cannot grant user consent", args[-1])
            with self.assertRaises(TrioError):
                sessions.handoff(self.task, "planner", "other-worker", "wrong task")
            with self.assertRaises(TrioError):
                sessions.handoff(self.task, "planner", "planner", "loop")
            other.save({**other.data(), "planner": data["worker"]})
            with self.assertRaises(TrioError):
                sessions.handoff(self.task, "planner", "worker", "ambiguous")
            send.assert_called_once()

    def test_standard_relay_limits_delivery_to_registered_roles(self):
        data = ids()
        self.task.save(data)
        folder = relay.outbox(self.task, "worker")
        folder.mkdir(parents=True)
        valid = folder / "good.msg"
        write(valid, ["reviewer", "Please review the changes."])
        with (
            patch.object(sessions, "running", return_value=set(ROLES)),
            patch.object(sessions, "capture") as queue,
        ):
            relay.forward(self.task, data, "worker", valid)
            self.assertTrue(valid.with_suffix(".ok").exists())
            self.assertEqual(queue.call_args.args[3], data["reviewer"])
            other = folder / "other.msg"
            write(other, [str(uuid.uuid4()), "wrong destination"])
            relay.forward(self.task, data, "worker", other)
            self.assertTrue(other.with_suffix(".error").exists())
            link = folder / "unsafe.msg"
            link.symlink_to(self.task.path)
            relay.forward(self.task, data, "worker", link)
            self.assertTrue(link.with_suffix(".error").exists())
            self.assertEqual(self.task.data(), data)
            queue.assert_called_once()

    def test_offline_relay_does_not_request_more_permissions(self):
        self.task.save(ids())
        with self.assertRaises(TrioError):
            relay.submit(self.task, "planner", "worker", "test")

    def test_missing_peer_blocks_handoff(self):
        self.task.save(ids())
        with (
            patch.object(sessions, "running", return_value={"planner"}),
            self.assertRaises(TrioError),
        ):
            sessions.handoff(self.task, "planner", "worker", "hello")

    def test_titles_are_not_identity(self):
        data = ids()
        self.task.save(data)
        terms = {
            "t1": {
                "created_ms": 123,
                "foreground": {
                    "pid": 12,
                    "name": "codex",
                    "argv": ["codex", "resume", data["planner"]],
                },
            },
            "t2": {
                "created_ms": 11,
                "foreground": {
                    "pid": 11,
                    "name": "codex",
                    "argv": ["codex", "resume", str(uuid.uuid4())],
                },
                "title": "Worker",
            },
        }
        with patch.object(herdr, "terminals", return_value=terms):
            self.assertEqual(herdr.locate(self.task), {"planner": "t1"})
            terms["t3"] = terms["t1"]
            with self.assertRaises(TrioError):
                herdr.locate(self.task)

    def test_layout_and_weights(self):
        def leaf(addr):
            return {"type": "block", "content": {"terminal": addr}}

        tree = {
            "type": "row",
            "children": [leaf("a"), {"type": "column", "children": [leaf("b"), leaf("c")]}],
        }
        self.assertEqual(herdr.shape(tree), ("row", "a", ("column", "b", "c")))
        self.assertTrue(herdr.equal_parts(tree))
        tree["children"][0]["size"] = {"weight": 0.67}
        self.assertFalse(herdr.equal_parts(tree))

    def test_setup_round_trip(self):
        menu = herdr.config() / "programs.json"
        existing = {"programs": {"other": {"run": ["other"]}}, "shells": ["custom"]}
        write(menu, existing)
        setup.integrations()
        setup.integrations()
        self.assertTrue(set(setup.ENTRIES) <= read(menu)["programs"].keys())
        skill = self.base / ".agents/skills/ai-trio/SKILL.md"
        self.assertTrue(skill.exists())
        setup.integrations(remove=True)
        self.assertFalse(skill.exists())
        self.assertEqual(read(menu), existing)

    def test_setup_protects_customizations(self):
        menu = herdr.config() / "programs.json"
        setup.integrations()
        edited = read(menu)
        edited["programs"]["ai-trio-portable"]["name"] = "My own"
        write(menu, edited)
        for mode in (True, False):
            with self.assertRaises(TrioError):
                setup.integrations(remove=mode)
        self.assertEqual(read(menu), edited)

    def test_setup_leaves_existing_skill_alone(self):
        path = self.base / ".claude/skills/ai-trio/SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text("local")
        with self.assertRaises(TrioError):
            setup.integrations()
        self.assertEqual(path.read_text(), "local")
        self.assertFalse((herdr.config() / "programs.json").exists())


if __name__ == "__main__":
    unittest.main()
