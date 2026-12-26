"""Discover reference repositories and share worktree ownership with AI Trio."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..project import ENGINES, Project, TrioError, git, home, lock, read, require, validate, write

TOOLS = (*ENGINES, "cursor")


def root():
    return home() / "workspace"


def registrations(folder):
    data = git(folder, "worktree", "list", "--porcelain", "-z")
    for block in data.split("\0\0"):
        if block:
            fields = dict(line.partition(" ")[::2] for line in block.split("\0") if line)
            yield Path(fields["worktree"]), fields


def reference(folder):
    # Running aiws from a linked checkout addresses its primary checkout.
    git(folder, "rev-parse", "--show-toplevel")
    main, meta = next(registrations(folder))
    require("bare" not in meta, "Choose a non-bare Git repository.")
    return Project.discover(main)


def index(project):
    return project.folder / "workspace.json"


def records(project):
    require(
        project.folder.resolve() == project.folder, f"Redirected project state: {project.folder}"
    )
    if not index(project).exists():
        return {}
    data = read(index(project))
    require(isinstance(data, dict), f"Invalid workspace index for {project.root}")
    require(
        data["root"] == str(project.root) and isinstance(data["trees"], dict),
        f"Invalid workspace index for {project.root}",
    )
    return data["trees"]


def save(project, trees):
    write(index(project), {"root": str(project.root), "trees": trees})


def known():
    """Include pre-aiws installations, even if their worker hasn't requested a tree."""
    for folder in sorted((home() / "projects").glob("*")):
        source = folder / "workspace.json"
        if not source.exists():
            source = next((p for engine in ENGINES for p in (folder / engine).glob("*.json")), None)
        if not source:
            continue
        path = source
        try:
            path = Path(read(source)["root"])
            require(path.is_absolute(), "Expected an absolute checkout path")
            project = Project.discover(path)
            require(project.folder == folder, "Checkout moved or replaced")
            yield project, None
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            TrioError,
            subprocess.SubprocessError,
        ) as e:
            yield None, f"{path}: {e}"


def directory(tool, name, kind="worktrees"):
    require(tool in TOOLS, "Unknown workspace tool.")
    folder = root() / tool / kind / validate(name)
    require(folder.resolve() == folder, f"Refusing redirected workspace path: {folder}")
    return folder


@dataclass(frozen=True)
class Tree:
    project: Project
    tool: str
    name: str
    path: Path
    base: str = ""
    link: Path | None = None
    identity: str | None = None

    @property
    def key(self):
        return f"{self.tool}/{self.name}"

    @property
    def label(self):
        if self.path.is_relative_to(self.project.folder):
            return f"{self.key}/{self.project.root.name}"
        return f"{self.key}/{self.path.name}"

    def verify(self):
        require(
            self.path.resolve() == self.path
            and (self.path / ".git").is_file()
            and Path(git(self.path, "rev-parse", "--show-toplevel")) == self.path
            and common(self.path) == common(self.project.root)
            and self.path != self.project.root
            and (self.identity is None or self.identity == self.file_id()),
            f"Unexpected checkout at {self.path}",
        )

    def file_id(self):
        info = self.path.stat()
        return f"{info.st_dev}:{info.st_ino}"

    def entry(self):
        return {
            "path": str(self.path),
            "base": self.base,
            "identity": self.file_id() if self.path.is_dir() else None,
            "link": str(self.link) if self.link else None,
        }


def common(folder):
    return Path(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()


def destination(project, tool, name, entry=None):
    folder = directory(tool, name)
    # Preserve v0.1.0 worker checkouts in place, including their uncommitted files.
    legacy = project.folder / "worktrees" / tool / name
    primary = folder / project.root.name
    alternate = folder / f"{project.root.name}-{project.key[:10]}"
    if entry is not None:
        require(
            isinstance(entry, dict)
            and isinstance(entry.get("path"), str)
            and isinstance(entry.get("base"), str)
            and (
                entry.get("link") is None
                or (isinstance(entry["link"], str) and Path(entry["link"]).is_absolute())
            ),
            "Invalid workspace record",
        )
        path = Path(entry["path"])
        require(path in (primary, alternate, legacy), f"Invalid managed destination: {path}")
        return Tree(
            project,
            tool,
            name,
            path,
            entry["base"],
            Path(entry["link"]) if entry["link"] else None,
            entry.get("identity"),
        )
    if os.path.lexists(legacy):
        return Tree(project, tool, name, legacy)
    # Repositories with identical directory names still get independent trees.
    path = primary
    if folder.exists():
        for other, _ in known():
            if (
                other
                and other != project
                and records(other).get(f"{tool}/{name}", {}).get("path") == str(primary)
            ):
                path = alternate
                break
    return Tree(project, tool, name, path)


def managed(project):
    result = {}
    for key, item in records(project).items():
        require(isinstance(item, dict), f"Invalid record for {key}")
        tool, name = key.split("/")
        tree = destination(project, tool, name, item)
        result[tree.path] = tree
    for engine in ENGINES:
        for task in project.tasks(engine):
            legacy = project.folder / "worktrees" / engine / task.name
            if os.path.lexists(legacy):
                result.setdefault(legacy, Tree(project, engine, task.name, legacy))
    return result


def task_path(task):
    entry = records(task.project).get(f"{task.engine}/{task.name}")
    return destination(task.project, task.engine, task.name, entry).path


def preflight(project, tool, name, branch=None):
    entry = records(project).get(f"{tool}/{name}")
    tree = destination(project, tool, name, entry)
    path = tree.path
    require(path.resolve() == path, f"Refusing redirected destination: {path}")
    if path.exists():
        require(
            entry is not None or path.is_relative_to(project.folder),
            f"Destination already exists: {path}",
        )
        tree.verify()
        if branch:
            require(
                git(path, "branch", "--show-current") == branch,
                f"{path} already exists on a different branch.",
            )
    else:
        require(
            not entry or entry.get("prepared"), f"Missing managed tree: {path}. Run aiws doctor."
        )
        require(path not in dict(registrations(project.root)), f"Stale Git registration: {path}")
        if branch:
            require(
                git(project.root, "check-ref-format", "--branch", branch) == branch
                and not branch.startswith("-"),
                "Use a literal Git branch name.",
            )
            require(
                not git(project.root, "branch", "--list", branch),
                f"Branch already exists: {branch}",
            )
        git(project.root, "rev-parse", "--verify", "HEAD")
    return tree


def create(projects, tool, name, branch=None, prepare=False):
    """Plan the entire batch first. Never roll back by deleting someone's work."""
    paths = []
    require(
        all(not home().is_relative_to(p.root) for p in projects),
        "Set AI_TRIO_HOME outside the checkout.",
    )
    with lock(home() / "workspace.lock"):
        if len(projects) > 1:
            for project in projects:
                preflight(project, tool, name, branch)
        for project in projects:
            tree = preflight(project, tool, name, branch)
            entries = records(project)
            if tree.path.exists():
                require(not prepare, f"Checkout exists: {tree.path}")
                if tree.key not in entries or entries[tree.key].get("prepared"):
                    entries[tree.key] = tree.entry()
                    save(project, entries)
            else:
                base = git(project.root, "rev-parse", "--verify", "HEAD")
                tree.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                if not prepare:
                    mode = ["-b", branch] if branch else ["--detach"]
                    git(project.root, "worktree", "add", *mode, str(tree.path), base, timeout=180)
                    tree.verify()
                entries[tree.key] = dict(tree.entry(), base=base, prepared=prepare)
                save(project, entries)
            paths.append(tree.path)
    return paths
