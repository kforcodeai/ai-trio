"""Local, per-checkout storage. Nothing in a Git checkout grants trust."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

ROLES = ("planner", "worker", "reviewer")
ENGINES = ("codex", "claude", "cursor")


class Team(NamedTuple):
    planner: str
    worker: str
    reviewer: str

    @classmethod
    def single(cls, engine):
        return cls(engine, engine, engine)

    def summary(self):
        return " · ".join(f"{role.title()} {agent}" for role, agent in self._asdict().items())


class TrioError(Exception):
    """An actionable error for the person at the terminal."""


def require(condition, message):
    if not condition:
        raise TrioError(message)


def capture(*args, cwd=None, timeout=12, input=None):
    result = subprocess.run(
        args, check=False, text=True, capture_output=True, cwd=cwd, timeout=timeout, input=input
    )
    if result.returncode:
        raise TrioError(result.stderr.strip() or f"{args[0]} exited with {result.returncode}")
    return result.stdout.strip()


def git(cwd, *args, timeout=30):
    # Keep NUL delimiters and whitespace in filenames. Do not inherit a caller's index.
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"):
        env.pop(key, None)
    result = subprocess.run(
        ["git", "--literal-pathspecs", "-C", cwd, *args],
        check=False,
        capture_output=True,
        env=env,
        timeout=timeout,
    )
    if result.returncode:
        raise TrioError(result.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return os.fsdecode(result.stdout.removesuffix(b"\n"))


def home():
    value = os.environ.get("AI_TRIO_HOME")
    path = Path(value).expanduser() if value else Path.home() / ".local/state/ai-trio"
    require(path.is_absolute(), "Use an absolute path for AI_TRIO_HOME.")
    return path.resolve()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write(path, content):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def write(path, obj):
    atomic_write(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


@contextmanager
def lock(path):
    import fcntl

    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def validate(name):
    require(
        re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", name),
        "Use 1–48 letters, digits, underscores or dashes. Start with a letter or digit.",
    )
    return name


@dataclass(frozen=True)
class Project:
    root: Path
    key: str

    @classmethod
    def discover(cls, cwd=None):
        try:
            root = Path(git(cwd or Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
            git_dir = Path(git(root, "rev-parse", "--absolute-git-dir")).resolve()
        except TrioError as error:
            raise TrioError("Start AI Trio inside a Git working tree.") from error
        # A replacement clone at the same path must get a new local identity.
        stat = git_dir.stat()
        key = hashlib.sha256(
            f"{root}\0{git_dir}\0{stat.st_dev}:{stat.st_ino}".encode()
        ).hexdigest()[:24]
        return cls(root, key)

    @property
    def folder(self):
        return home() / "projects" / self.key

    @property
    def full(self):
        path = self.folder / "trust.json"
        return path.exists() and read(path) == {"root": str(self.root), "full_access": True}

    def set_full(self, enabled):
        require(
            not any(
                os.getenv(k)
                for k in (
                    "AI_TRIO_ID",
                    "CODEX_THREAD_ID",
                    "CLAUDE_CODE_ENTRYPOINT",
                    "CURSOR_CONVERSATION_ID",
                    "AI_TRIO_ENGINE",
                )
            ),
            "Set trust yourself in a regular shell outside the agent session.",
        )
        path = self.folder / "trust.json"
        if enabled:
            write(path, {"root": str(self.root), "full_access": True})
        else:
            path.unlink(missing_ok=True)

    def tasks(self, engine=None):
        require(engine is None or engine in ENGINES, "Unknown agent.")
        for tool in (engine,) if engine else ENGINES:
            for path in sorted((self.folder / tool).glob("*.json")):
                yield Task(self, tool, validate(path.stem))


def saved_team(record):
    if "agents" not in record:
        return None
    agents = record["agents"]
    require(
        isinstance(agents, dict)
        and set(agents) == set(ROLES)
        and all(value in ENGINES for value in agents.values()),
        "Invalid saved CLI assignments.",
    )
    return Team(**agents)


@dataclass(frozen=True)
class Task:
    project: Project
    # Worktree ownership and the on-disk namespace always follow Worker.
    engine: str
    name: str
    configured: Team | None = None

    def __post_init__(self):
        validate(self.name)
        require(self.engine in ENGINES, "Unknown agent.")
        if self.path.exists():
            saved = saved_team(read(self.path))
            require(
                self.configured is None or saved == self.configured,
                "This task already uses different CLIs. Choose a new task name.",
            )
            object.__setattr__(self, "configured", saved)
        require(
            self.team.worker == self.engine and all(e in ENGINES for e in self.team),
            "Saved CLI assignments do not match this workspace.",
        )

    @property
    def team(self):
        return self.configured or Team.single(self.engine)

    def agent(self, role):
        require(role in ROLES, "Unknown role.")
        return getattr(self.team, role)

    @property
    def mixed(self):
        return len(set(self.team)) > 1

    @property
    def resume_command(self):
        return f"ai-trio {self.name}" + ("" if self.configured else f" --{self.engine}")

    @property
    def path(self):
        return self.project.folder / self.engine / f"{self.name}.json"

    @property
    def title(self):
        if self.mixed:
            return self.name + " · Trio"
        return self.name + {"claude": " · Claude", "cursor": " · Cursor"}.get(self.engine, "")

    @property
    def runtime(self):
        return self.path.with_suffix(".d")

    def scratch(self, role):
        from .ws.store import directory

        require(role in ROLES, "Unknown role.")
        folder = directory(self.engine, self.name, "scratch") / self.project.key / role
        require(folder.resolve() == folder, "Refusing redirected task scratch folder.")
        return folder

    @property
    def prefix(self):
        return f"{self.name}-{self.project.key[:10]}" + (f"-{self.engine}" if self.mixed else "")

    @property
    def worktree(self):
        from .ws.store import task_path

        return task_path(self)

    def data(self):
        if not self.path.exists():
            return {}
        require(self.path.name in os.listdir(self.path.parent), "Match the original task's case.")
        saved = read(self.path)
        require(saved["root"] == str(self.project.root), "Saved checkout does not match.")
        require(saved_team(saved) == self.configured, "CLI assignments changed. Reopen the task.")
        roles = saved["roles"]
        require(
            set(roles) <= set(ROLES) and len(roles) == len(set(roles.values())),
            "Invalid role map. Check local state before continuing.",
        )
        for value in roles.values():
            require(str(uuid.UUID(value)) == value, "Invalid session ID.")
        return roles

    def save(self, roles):
        record = {"root": str(self.project.root), "roles": roles}
        if self.configured:
            record["agents"] = self.team._asdict()
        if self.path.exists():
            self.data()  # Do not overwrite a conflicting registration after a concurrent launch.
        write(self.path, record)

    def workspace(self):
        """Create an isolated checkout on demand. Never reset existing work."""
        require(set(self.data()) == set(ROLES), "Start the trio first.")
        from .ws.store import create

        return create([self.project], self.engine, self.name)[0]
