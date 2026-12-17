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

ROLES = ("planner", "worker", "reviewer")
ENGINES = ("codex", "claude")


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
            root = Path(capture("git", "rev-parse", "--show-toplevel", cwd=cwd)).resolve()
            git_dir = Path(capture("git", "rev-parse", "--absolute-git-dir", cwd=root)).resolve()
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
                os.getenv(k) for k in ("AI_TRIO_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_ENTRYPOINT")
            ),
            "Set trust yourself in a regular shell outside the agent session.",
        )
        path = self.folder / "trust.json"
        if enabled:
            write(path, {"root": str(self.root), "full_access": True})
        else:
            path.unlink(missing_ok=True)

    def tasks(self, engine):
        require(engine in ENGINES, "Unknown agent.")
        for path in sorted((self.folder / engine).glob("*.json")):
            yield Task(self, engine, validate(path.stem))


@dataclass(frozen=True)
class Task:
    project: Project
    engine: str
    name: str

    def __post_init__(self):
        validate(self.name)
        require(self.engine in ENGINES, "Unknown agent.")

    @property
    def path(self):
        return self.project.folder / self.engine / f"{self.name}.json"

    @property
    def title(self):
        return self.name if self.engine == "codex" else f"{self.name} · Claude"

    @property
    def prefix(self):
        return f"{self.name}-{self.project.key[:10]}"

    @property
    def worktree(self):
        return self.project.folder / "worktrees" / self.engine / self.name

    def data(self):
        if not self.path.exists():
            return {}
        require(self.path.name in os.listdir(self.path.parent), "Match the original task's case.")
        saved = read(self.path)
        require(saved["root"] == str(self.project.root), "Saved checkout does not match.")
        roles = saved["roles"]
        require(
            set(roles) <= set(ROLES) and len(roles) == len(set(roles.values())),
            "Invalid role map. Check local state before continuing.",
        )
        for value in roles.values():
            require(str(uuid.UUID(value)) == value, "Invalid session ID.")
        return roles

    def save(self, roles):
        write(self.path, {"root": str(self.project.root), "roles": roles})

    def workspace(self):
        """Create an isolated checkout on demand. Never reset existing work."""
        require(set(self.data()) == set(ROLES), "Start the trio first.")
        path = self.worktree

        def common(folder):
            return Path(
                capture(
                    "git", "rev-parse", "--path-format=absolute", "--git-common-dir", cwd=folder
                )
            ).resolve()

        with lock(self.project.folder / "lock"):
            if not path.exists():
                path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                capture(
                    "git",
                    "worktree",
                    "add",
                    "--detach",
                    str(path),
                    "HEAD",
                    cwd=self.project.root,
                    timeout=180,
                )
            require(
                not path.is_symlink()
                and Project.discover(path).root == path
                and common(path) == common(self.project.root),
                "The destination is not this task's Git worktree. No files reset.",
            )
        return path
