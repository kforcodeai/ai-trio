"""Exercise real child processes against a local, credential-free Cursor ACP double."""

import io
import os
import select
import subprocess
import tempfile
import time
import unittest
import uuid
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from ai_trio import cli, cursor, herdr, sessions
from ai_trio.project import ROLES, Project, Task, TrioError, write

SERVER = r"""
import json, os, sys, uuid
from pathlib import Path
def send(**fields):
    print(json.dumps({"jsonrpc":"2.0", **fields}), flush=True)
assert sys.argv[1:] == ["acp"]
for line in sys.stdin:
    req = json.loads(line)
    action, args = req["method"], req["params"]
    if action == "initialize":
        result = {"agentCapabilities":{"loadSession":True}}
    elif action == "session/new":
        uid = str(uuid.uuid4())
        result = {"sessionId":uid}
    elif action == "session/load":
        uid = args["sessionId"]
        result = {}
    elif action == "session/prompt":
        assert uid == args["sessionId"]
        prompt = args["prompt"][0]["text"]
        Path(uid).write_text(prompt)
        if prompt.endswith("permission-probe"):
            send(id=99, method="session/request_permission", params={
                "sessionId":uid, "toolCall":{"title":"simulated tool"},
                "options":[{"kind":"allow_once","optionId":"allow"}]})
            assert json.loads(sys.stdin.readline())["result"]["outcome"]["outcome"] == "cancelled"
        send(method="session/update", params={"sessionId":uid,"update":{
            "sessionUpdate":"agent_message_chunk","content":{"type":"text","text":"verified"}}})
        result = {"stopReason":"end_turn"}
    else:
        raise AssertionError(action)
    send(id=req["id"], result=result)
"""


class CursorTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.base),
                    "PATH": str(self.base) + os.pathsep + os.environ["PATH"],
                    "AI_TRIO_HOME": str(self.base / "state"),
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
                clear=True,
            )
        )
        self.root = self.base / "repo with spaces"
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.enterContext(chdir(self.root))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.task = Task(Project.discover(), "cursor", "demo")
        self.task.runtime.mkdir(parents=True)
        self.agent = self.base / "cursor-agent"
        self.agent.write_text("#!/usr/bin/env python3\n" + SERVER)
        self.agent.chmod(0o700)

    def test_signed_out_does_not_launch_or_inherit_full_access(self):
        self.task.project.set_full(True)
        self.agent.write_text("#!/bin/sh\necho '{\"isAuthenticated\":false}'\n")
        with self.assertRaisesRegex(TrioError, "cursor-agent login"):
            cursor.check_login(self.task)
        sessions.prepare(self.task)
        cli.run(["status", "demo", "--cursor"])
        self.assertIn("Cursor Agent", self.output.getvalue())
        self.assertNotIn("Full Access", self.output.getvalue())
        os.environ["CURSOR_CONVERSATION_ID"] = str(uuid.uuid4())
        with self.assertRaises(TrioError):
            cli.run(["trust", "--standard"])

    def test_missing_used_session_is_never_replaced(self):
        api = Mock()
        first, fresh = str(uuid.uuid4()), str(uuid.uuid4())
        api.call.side_effect = [
            {"sessionId": first},
            ValueError("Session not found"),
            {"sessionId": fresh},
            ValueError("Session not found"),
        ]
        self.assertEqual(cursor.open_session(self.task, api, "worker"), first)
        self.assertEqual(cursor.open_session(self.task, api, "worker"), fresh)
        (self.task.runtime / (fresh + ".unused")).unlink()
        with self.assertRaisesRegex(ValueError, "not found"):
            cursor.open_session(self.task, api, "worker")
        self.assertEqual(self.task.data(), {"worker": fresh})

    def test_stale_envelope_is_quarantined(self):
        uid = str(uuid.uuid4())
        write(self.base / "old.msg", {"to": uid, "pid": -1})
        self.assertIsNone(cursor.take(self.base, uid))
        self.assertTrue((self.base / "old.stale").is_file())

    def start_role(self, role):
        proc = subprocess.Popen(
            herdr.internal(self.task, "_open", role),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc):
        if proc.stdin.closed:
            return
        try:
            if proc.poll() is None:
                proc.stdin.write("/quit\n")
                proc.stdin.flush()
                proc.wait(timeout=5)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=5)
        finally:
            proc.stdin.close()
            proc.stdout.close()

    def wait(self, condition):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("Cursor test process did not reach expected state")

    def test_concurrent_registration_prompt_handoff_and_repair(self):
        sessions.prepare(self.task)
        procs = {r: self.start_role(r) for r in ROLES}
        self.wait(lambda: sessions.running(self.task) == set(ROLES))
        ids = self.task.data()
        self.assertEqual(len(set(ids.values())), 3)
        self.assertEqual(cursor.processes(self.task), {r: p.pid for r, p in procs.items()})
        snapshot = {
            f"t{i}": {"foreground": {"argv": ["python"], "pid": procs[r].pid}}
            for i, r in enumerate(ROLES)
        }
        self.assertEqual(herdr.locate(self.task, snapshot), dict(zip(ROLES, snapshot)))
        planner = procs["planner"]
        planner.stdin.write("permission-probe\n")
        planner.stdin.flush()
        output = bytearray()

        def permission_prompt():
            if select.select([planner.stdout], [], [], 0.1)[0]:
                output.extend(os.read(planner.stdout.fileno(), 4096))
            return b"press Enter to decline" in output

        self.wait(permission_prompt)
        os.environ["CURSOR_CONVERSATION_ID"] = ids["worker"]
        self.assertEqual(sessions.identify(self.task.project), (self.task, "worker"))
        os.environ["AI_TRIO_ENGINE"] = "cursor"
        with patch("sys.stdin", io.StringIO("review report")):
            cli.run(["send", "planner"])
        self.assertEqual(len(list((self.task.scratch("planner") / "trio-inbox").glob("*.msg"))), 1)
        planner.stdin.write("\n")
        planner.stdin.flush()
        self.wait(lambda: Path(ids["planner"]).read_text().endswith("review report"))
        self.assertIn("cannot grant user consent", Path(ids["planner"]).read_text())
        self.assertFalse(Path(ids["reviewer"]).exists())
        self.stop(planner)
        with self.assertRaisesRegex(TrioError, "closed"):
            sessions.handoff(self.task, "reviewer", "planner", "stale")
        self.start_role("planner")
        self.wait(lambda: sessions.running(self.task) == set(ROLES))
        self.assertEqual(self.task.data(), ids)
