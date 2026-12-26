"""Explicit move and retirement operations. Never reset, prune, or delete a ref."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .. import sessions
from ..project import ENGINES, Task, git, home, lock, require
from .health import clean_files, idle_git
from .store import destination, known, managed, records, registrations, save
from .view import inventory, label, select


def linux_working_directories(processes):
    # Linux can hide cwd even for individual processes owned by the same user.
    hidden = False
    visible = False
    for process in processes:
        try:
            if process.stat().st_uid == os.getuid():
                path = Path(os.readlink(process / "cwd"))
                visible = True
                yield path
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            hidden = True
    require(visible, "Cannot check active working directories in /proc.")
    if hidden:
        print(
            "Warning: Linux hid some working directories. Close tools using this checkout.",
            file=sys.stderr,
        )


def working_directories():
    yield Path.cwd()
    if sys.platform.startswith("linux") and Path("/proc/self/cwd").exists():
        yield from linux_working_directories(Path("/proc").glob("[0-9]*"))
        return
    require(shutil.which("lsof"), "Install lsof to check active working directories.")
    result = subprocess.run(
        ["lsof", "-nP", "-a", "-u", str(os.getuid()), "-d", "cwd", "-F0n"],
        check=False,
        capture_output=True,
        timeout=20,
    )
    require(result.returncode == 0, "Cannot check active working directories.")
    for item in os.fsdecode(result.stdout).split("\0"):
        if item.startswith("n/"):
            yield Path(item[1:])


def idle(tree):
    tree.verify()
    require(
        not any(p and p.root == tree.path for p, _ in known()),
        "This worktree is itself a saved trio project. Preserve it.",
    )
    meta = dict(registrations(tree.project.root)).get(tree.path)
    require(
        meta is not None and "locked" not in meta and "prunable" not in meta,
        f"Missing or locked worktree: {tree.path}",
    )
    idle_git(tree.path)
    if tree.tool in ENGINES:
        task = Task(tree.project, tree.tool, tree.name)
        require(not sessions.running(task), "Close the active trio before retiring its worktree.")
    require(
        not any(p.is_relative_to(tree.path) for p in working_directories()),
        f"Active working directory in {tree.path}. Close it first.",
    )
    return meta


def protect(tree):
    path = tree.path
    require(
        tree.tool != "outside" and managed(tree.project).get(path) == tree,
        "Only managed worktrees can be retired.",
    )
    meta = idle(tree)
    clean_files(path)
    require(
        not git(path, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"),
        "Ignored files present. Check git status --ignored first.",
    )
    require(
        not any(
            item and (item[0].islower() or item[0] == "S")
            for item in git(path, "ls-files", "-v", "-z").split("\0")
        ),
        "Inspect files marked assume-unchanged or skip-worktree first.",
    )
    head = git(path, "rev-parse", "--verify", "HEAD")
    require(head == meta["HEAD"], "HEAD changed during inspection.")
    require(
        git(
            tree.project.root,
            "for-each-ref",
            "--format=%(refname)",
            "--contains",
            head,
            "refs/heads",
            "refs/tags",
            "refs/remotes",
        ),
        "Preserve the detached commit on a branch or tag first.",
    )
    if tree.link:
        require(
            tree.link.is_symlink() and os.readlink(tree.link) == str(path),
            "Compatibility link changed. Inspect it before cleanup.",
        )


def clean(projects, key, apply):
    with lock(home() / "workspace.lock"):
        tree = select(inventory(projects), key)
        require(
            not apply or key == tree.label, "Use the full TOOL/TASK/REPO identifier with --apply."
        )
        protect(tree)
        if not apply:
            print(f"Preview: remove {label(tree.path)}. Preserve all branches.")
            if tree.link:
                print("Remove compatibility link", label(tree.link))
            print(f"Confirm with aiws clean {shlex.quote(label(tree.label))} --apply")
            return
        entries = records(tree.project)
        git(tree.project.root, "worktree", "remove", str(tree.path), timeout=180)
        if tree.link and tree.link.is_symlink() and os.readlink(tree.link) == str(tree.path):
            tree.link.unlink()
        entries.pop(tree.key, None)
        save(tree.project, entries)
        if tree.path.parent.is_dir() and not any(tree.path.parent.iterdir()):
            tree.path.parent.rmdir()
        print(f"Removed {label(tree.path)}. Branches retained.")


def detect(tree):
    for tool, folder in (
        ("codex", sessions.profile("codex") / "worktrees"),
        ("claude", sessions.profile("claude") / "worktrees"),
        ("claude", tree.project.root / ".claude/worktrees"),
        ("cursor", sessions.profile("cursor") / "worktrees"),
    ):
        if tree.path.is_relative_to(folder):
            return tool
    return None


def move(tree, tool, name, apply):
    project = tree.project
    source = tree.path
    dest = destination(project, tool, name)
    entries = records(project)
    require(
        dest.key not in entries and not os.path.lexists(dest.path),
        f"Task already exists: {dest.key}",
    )
    require(
        not dest.path.is_relative_to(source) and not dest.path.is_relative_to(project.root),
        "Set AI_TRIO_HOME outside the checkout.",
    )
    require(not (dest.path.parent / ".git").exists(), "Destination is already a repository.")
    meta = idle(tree)
    if tool in ENGINES:
        require(
            not sessions.running(Task(project, tool, name)),
            "Close the active trio before collecting.",
        )
    require(
        not any(p.is_symlink() and not os.path.isabs(os.readlink(p)) for p in source.iterdir()),
        f"Review relative links before moving {source}",
    )
    print("Move" if apply else "Preview:", label(source), "→", label(dest.path), "(keep old link)")
    if not apply:
        return
    dest.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    require(source.stat().st_dev == dest.path.parent.stat().st_dev, "Cross-device move refused.")
    git(project.root, "worktree", "move", str(source), str(dest.path), timeout=180)
    try:
        dest.verify()
        source.symlink_to(dest.path, target_is_directory=True)
        entries[dest.key] = dict(dest.entry(), base=meta["HEAD"], link=str(source))
        save(project, entries)
    except Exception:
        if source.is_symlink() and os.readlink(source) == str(dest.path):
            source.unlink()
        if not os.path.lexists(source):
            git(project.root, "worktree", "move", str(dest.path), str(source), timeout=180)
        raise


def collect(projects, source, tool, name, apply):
    with lock(home() / "workspace.lock"):
        outside = [tree for tree in inventory(projects) if tree.tool == "outside"]
        if source:
            require(tool and name, "Specify --tool and --task with --from.")
            outside = [t for t in outside if t.path == source]
            require(len(outside) == 1, "Choose an external, registered linked worktree.")
        else:
            require(not tool and not name, "Use --from to choose a custom tool and task.")
        if not outside:
            print("No external worktrees.")
        for tree in outside:
            owner = tool or detect(tree)
            if owner is None:
                print("Manual review:", label(tree.path))
                continue
            task = name or (
                tree.path.parent.name
                if tree.path.name == tree.project.root.name
                else tree.path.name
            )
            move(tree, owner, task, apply)
