"""Local text outboxes for Codex sessions using workspace-write permissions.

Only the launcher routes to other CLIs. Requests cannot select an executable,
environment, working directory, command-line flags, or destination UUID.
"""

import json
import os
import re
import stat
import subprocess
import time
import uuid

from . import sessions
from .project import ROLES, TrioError, require


def outbox(task, role):
    require(role in ROLES, "Unknown sender.")
    folder = task.path.parent / "outbox" / task.name / role
    require(folder.resolve() == folder, "Refusing redirected outbox.")
    return folder


def active(task):
    import fcntl

    try:
        with task.path.with_suffix(".relay").open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def submit(task, source, dest, message):
    if task.agent(source) != "codex":
        return sessions.handoff(task, source, dest, message)
    if not active(task):
        require(task.project.full, "Relay is offline. Restore this task from a shell.")
        return sessions.handoff(task, source, dest, message)
    require(dest in ROLES and source != dest, "Choose another role in the same task.")
    require(0 < len(message.strip().encode()) <= 24000, "Send 1–24000 bytes.")
    path = outbox(task, source) / (uuid.uuid4().hex + ".msg")
    tmp = path.with_suffix(".part")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump([dest, message], f, ensure_ascii=False)
        tmp.replace(path)
        end = time.monotonic() + 32
        while time.monotonic() < end:
            for result in (".ok", ".error"):
                reply = path.with_suffix(result)
                if reply.is_file():
                    reply.unlink(missing_ok=True)
                    require(
                        result == ".ok", "Relay failed. Verify the peer is open before retrying."
                    )
                    return
            time.sleep(0.15)
        raise TrioError("No queue confirmation. Check with the peer before retrying.")
    finally:
        tmp.unlink(missing_ok=True)
        path.unlink(missing_ok=True)


def forward(task, ids, role, path):
    claimed = path.with_suffix(".sending")
    path.rename(claimed)
    result = ".error"
    try:
        fd = os.open(claimed, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            require(
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid()
                and info.st_nlink == 1
                and info.st_size <= 150000
                and abs(time.time() - info.st_mtime) < 20,
                "Invalid or stale request.",
            )
            dest, message = json.loads(handle.read(150001))
        require(isinstance(message, str) and task.data() == ids, "Registration changed.")
        sessions.handoff(task, role, dest, message)
        result = ".ok"
    except (OSError, TrioError, TypeError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    finally:
        claimed.unlink(missing_ok=True)
        path.with_suffix(result).touch(mode=0o600, exist_ok=False)


def serve(task):
    import fcntl

    require("codex" in task.team, "Only Codex uses the local relay.")
    ids = task.data()
    with task.path.with_suffix(".relay").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        while sessions.running(task) and task.data() == ids:
            for role in ROLES:
                if task.agent(role) != "codex":
                    continue
                for path in outbox(task, role).glob("*.msg"):
                    if re.fullmatch("[0-9a-f]{32}[.]msg", path.name):
                        try:
                            forward(task, ids, role, path)
                        except OSError:
                            continue
            time.sleep(0.4)
