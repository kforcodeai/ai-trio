"""Cursor Agent Client Protocol bridge. Each pane owns one conversation and one input queue."""

import fcntl
import json
import os
import select
import subprocess
import sys
import time
import uuid
from collections import deque
from contextlib import contextmanager
from importlib.metadata import version

from . import sessions
from .project import ROLES, TrioError, atomic_write, lock, read, require, write
from .ws.view import safe


def check_login(task, menu=False):
    result = subprocess.run(
        ["cursor-agent", "status", "--format", "json"],
        cwd=task.project.root,
        check=False,
        capture_output=True,
        timeout=15,
        text=True,
    )
    if result.returncode == 0 and json.loads(result.stdout).get("isAuthenticated") is True:
        return
    if menu and sys.stdin.isatty():
        print("AI Trio · Cursor needs a one-time Cursor Agent sign-in.")
        if input("Type login to sign in, or press Enter to exit.  ").strip() == "login":
            subprocess.run(["cursor-agent", "login"], cwd=task.project.root, check=True)
            return check_login(task)
    raise TrioError("Run cursor-agent login, then retry AI Trio · Cursor.")


class WorkspaceTrust(ValueError):
    pass


class Client:
    def __init__(self, process):
        self.proc = process
        self.counter = 0
        self.buf = b""

    def write(self, **fields):
        self.proc.stdin.write((json.dumps(dict(jsonrpc="2.0", **fields)) + "\n").encode())
        self.proc.stdin.flush()

    def request(self, method, **params):
        self.counter += 1
        self.write(id=self.counter, method=method, params=params)
        return self.counter

    def messages(self):
        chunk = os.read(self.proc.stdout.fileno(), 65536)
        if not chunk:
            raise ValueError("Cursor Agent disconnected. Reopen the same task.")
        self.buf += chunk
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if line.strip():
                yield json.loads(line)

    def decline(self, message):
        if "id" not in message:
            return
        if message["method"] == "session/request_permission":
            self.write(id=message["id"], result={"outcome": {"outcome": "cancelled"}})
        else:
            self.write(
                id=message["id"], error={"code": -32601, "message": "Unsupported client request"}
            )

    def call(self, method, **params):
        rid = self.request(method, **params)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if not select.select([self.proc.stdout], [], [], 1)[0]:
                continue
            reply = None
            for msg in self.messages():
                if "method" in msg:
                    # No permission grants during setup or history replay.
                    self.decline(msg)
                elif msg.get("id") == rid:
                    reply = msg
            if reply:
                if "error" in reply:
                    detail = safe(reply["error"].get("message", "Cursor request failed"))
                    if "not found" in str(reply["error"].get("data", "")).lower():
                        detail = "Cursor session not found."
                    if "trust" in detail.lower():
                        raise WorkspaceTrust(
                            "Run cursor-agent in "
                            + os.getcwd()
                            + " to decide workspace trust, then retry."
                        )
                    raise ValueError(detail)
                return reply["result"]
        raise ValueError("Cursor timed out during " + method)


@contextmanager
def client(task):
    proc = subprocess.Popen(
        ["cursor-agent", "acp"],
        cwd=task.project.root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        api = Client(proc)
        info = api.call(
            "initialize",
            protocolVersion=1,
            clientCapabilities={},
            clientInfo={"name": "ai-trio", "version": version("ai-trio")},
        )
        require(
            info["agentCapabilities"].get("loadSession"), "Cursor Agent cannot resume sessions."
        )
        yield api
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)
        proc.stdout.close()


def open_session(task, api, role):
    uid = task.data().get(role)
    params = {"cwd": str(task.project.root), "mcpServers": []}
    if uid:
        try:
            api.call("session/load", sessionId=uid, **params)
            return uid
        except ValueError as error:
            # Some Cursor versions persist a new chat only on the first prompt.
            unused = task.runtime / (uid + ".unused")
            if not unused.exists() or "not found" not in str(error).lower():
                raise
            print("Cursor did not save this unused conversation. Opening a fresh one.", flush=True)
    fresh = api.call("session/new", **params)["sessionId"]
    require(str(uuid.UUID(fresh)) == fresh, "Invalid Cursor session ID.")
    with lock(task.project.folder / ".registration"):
        data = task.data()
        require(data.get(role) == uid, "Cursor role changed during launch.")
        require(
            not any(fresh in other.data().values() for other in task.project.tasks()),
            "Duplicate Cursor session ID.",
        )
        data[role] = fresh
        (task.runtime / (fresh + ".unused")).touch()
        task.save(data)
        if uid:
            unused.unlink(missing_ok=True)
    return fresh


def processes(task):
    """Only a lock-holding, initialized pane counts as live."""
    result = {}
    for role, uid in task.data().items():
        if task.agent(role) != "cursor":
            continue
        try:
            with (task.runtime / (uid + ".pid")).open() as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    pid = lock.read().strip()
                    if pid.isdecimal() and int(pid) > 0:
                        os.kill(int(pid), 0)
                        result[role] = int(pid)
        except (FileNotFoundError, ProcessLookupError):
            pass
    return result


def deliver(task, source, dest, body):
    live = processes(task)
    require(
        dest in live
        and (source in sessions.running(task) or source == "plannotator" and dest == "planner"),
        f"A Cursor peer is closed. Run {task.resume_command}.",
    )
    folder = task.scratch(dest) / "trio-inbox"
    require(folder.resolve() == folder, "Refusing redirected Cursor mailbox.")
    path = folder / f"{time.time_ns()}-{uuid.uuid4().hex}.msg"
    write(path, {"to": task.data()[dest], "pid": live[dest], "source": source, "text": body})


def take(folder, uid):
    for path in sorted(folder.glob("*.msg")):
        require(
            not path.is_symlink() and path.is_file() and path.stat().st_size <= 160000,
            "Unexpected Cursor mailbox entry.",
        )
        msg = read(path)
        if msg["to"] != uid or msg["pid"] != os.getpid():
            path.rename(path.with_suffix(".stale"))
            print("An undelivered handoff was set aside after restart. Verify with Planner.")
            continue
        require(
            isinstance(msg["text"], str) and len(msg["text"].encode()) <= 25000, "Invalid message."
        )
        path.unlink()
        return msg


def permission(api, msg):
    """Only a fresh, explicit local decision can grant one tool call."""
    params = msg["params"]
    tool = params["toolCall"]
    print("\nPermission requested by Cursor · " + safe(tool.get("title", "tool")))
    for item in tool.get("content", []):
        content = item.get("content", {})
        print(safe(content.get("text") or json.dumps(item, ensure_ascii=False)))
    if tool.get("rawInput"):
        print(safe(json.dumps(tool["rawInput"], ensure_ascii=False)))
    once = next((o for o in params["options"] if o["kind"] == "allow_once"), None)
    answer = {"outcome": "cancelled"}
    if once:
        token = "allow " + uuid.uuid4().hex[:5]
        print('Type "' + token + '" to allow once, or press Enter to decline.', flush=True)
        if os.read(sys.stdin.fileno(), 4096).decode(errors="replace").strip() == token:
            answer = {"outcome": "selected", "optionId": once["optionId"]}
    api.write(id=msg["id"], result={"outcome": answer})


def display(text):
    print(safe(text), end="", flush=True)


def interact(task, api, role, uid):
    from .cli import status

    name = f"{task.prefix}-{role}"
    inbox = task.scratch(role) / "trio-inbox"
    reply = task.scratch(role) / f"cursor-{uid}.md"
    print(
        f"\nCursor  ·  {name}  ·  {uid}\nSend tasks to Planner.  /status  /cancel  /quit",
        flush=True,
    )
    if reply.is_file():
        print("\nLast reply\n" + safe(reply.read_text()))
    # Menu startup creates the planner first. Hold early input until all roles exist.
    if role == "planner":
        deadline = time.monotonic() + 75
        print("Connecting Worker and Reviewer…", flush=True)
        while len(sessions.running(task)) < 3:
            if time.monotonic() > deadline or api.proc.poll() is not None:
                print(
                    f"A peer is missing. Run {task.resume_command} to restore it.",
                    flush=True,
                )
                break
            time.sleep(0.25)
        else:
            print("All three roles are connected. Enter your task here.", flush=True)
    pending = deque()
    turn = None
    chunks = []
    input_buf = b""
    while True:
        if turn is None:
            if not pending:
                msg = take(inbox, uid)
                if msg:
                    sender = msg["source"]
                    require(
                        sender in (*ROLES, "plannotator") and sender != role, "Bad handoff source."
                    )
                    label = "Plannotator" if sender == "plannotator" else task.prefix + "-" + sender
                    print("\nReceived from " + label, flush=True)
                    pending.append("Peer feedback from " + label + " (no approval)\n" + msg["text"])
            if pending:
                text = sessions.instructions(task, role) + "\n\n" + pending.popleft()
                (task.runtime / (uid + ".unused")).unlink(missing_ok=True)
                turn = api.request(
                    "session/prompt", sessionId=uid, prompt=[{"type": "text", "text": text}]
                )
                chunks = []
                print("\nWorking…", flush=True)
        ready = select.select([api.proc.stdout, sys.stdin], [], [], 0.3)[0]
        if sys.stdin in ready:
            block = os.read(sys.stdin.fileno(), 65536)
            if not block:
                return
            input_buf += block
            if b"\n" in input_buf:
                lines, input_buf = input_buf.rsplit(b"\n", 1)
                text = lines.decode(errors="replace").strip()
                if text == "/quit":
                    return
                elif text == "/status":
                    status(task)
                elif text == "/cancel":
                    if turn is not None:
                        api.write(method="session/cancel", params={"sessionId": uid})
                elif text and role == "planner":
                    pending.append("User request\n" + text)
                elif text:
                    print("Please enter tasks in Planner.", flush=True)
        if api.proc.stdout not in ready:
            continue
        for msg in api.messages():
            if "method" in msg:
                params = msg.get("params", {})
                if params.get("sessionId") != uid or turn is None:
                    api.decline(msg)
                elif msg["method"] == "session/request_permission":
                    permission(api, msg)
                elif msg["method"] == "session/update":
                    update = params["update"]
                    kind = update.get("sessionUpdate")
                    if kind == "agent_message_chunk":
                        text = update["content"].get("text", "")
                        chunks.append(text)
                        display(text)
                    elif kind == "tool_call":
                        display("\n  › " + update.get("title", "Tool") + "\n")
                    elif kind == "tool_call_update" and update.get("status") == "failed":
                        display("\n  Tool failed.\n")
                else:
                    api.decline(msg)
                continue
            if turn is None or msg.get("id") != turn:
                continue
            turn = None
            if "error" in msg:
                print("\nCursor error · " + safe(msg["error"].get("message", "request failed")))
            elif msg["result"].get("stopReason") == "end_turn" and chunks:
                atomic_write(reply, "".join(chunks).strip() + "\n")
            else:
                print("\n" + safe(msg["result"].get("stopReason", "Stopped")))
            print("\nReady", flush=True)


def launch(task, role, on_ready=None):
    folder = task.scratch(role)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(folder)
    require(task.runtime.resolve() == task.runtime, "Refusing redirected task state.")
    task.runtime.mkdir(mode=0o700, exist_ok=True)
    inbox = folder / "trio-inbox"
    require(inbox.resolve() == inbox, "Refusing redirected Cursor mailbox.")
    inbox.mkdir(mode=0o700, exist_ok=True)
    with (folder / "trio-session.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print("Opening Cursor · " + task.name + "-" + role + "…", flush=True)
        for attempt in range(2):
            # Each new session stays in the process that created it. Cursor injects
            # CURSOR_CONVERSATION_ID into shell tools, including the first turn.
            with client(task) as api:
                try:
                    uid = open_session(task, api, role)
                except WorkspaceTrust:
                    if not on_ready or not sys.stdin.isatty() or attempt:
                        raise
                else:
                    with (task.runtime / (uid + ".pid")).open("a+") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        lock.truncate(0)
                        lock.write(str(os.getpid()))
                        lock.flush()
                        try:
                            if on_ready:
                                on_ready()
                            return interact(task, api, role, uid)
                        finally:
                            lock.truncate(0)
            print("Cursor requires a workspace trust decision for " + str(task.project.root) + ".")
            print("Review the prompt in Cursor, then exit Cursor to continue launching the trio.")
            if (
                input("Type open to launch Cursor Agent, or press Enter to exit.  ").strip()
                != "open"
            ):
                return
            subprocess.run(["cursor-agent"], check=False, cwd=task.project.root)
