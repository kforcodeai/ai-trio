"""Reference checkout health and read-only workspace diagnostics."""

import os
import subprocess
from pathlib import Path

from ..project import ENGINES, TrioError, git, require
from .store import TOOLS, managed, records, registrations, root
from .view import label

OPERATIONS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-apply",
    "rebase-merge",
    "BISECT_LOG",
    "index.lock",
    "sequencer",
)


def idle_git(path):
    git_dir = Path(git(path, "rev-parse", "--absolute-git-dir"))
    for marker in OPERATIONS:
        require(not os.path.lexists(git_dir / marker), f"Git operation in progress ({marker})")


def clean_files(path):
    require(
        not git(
            path,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--ignore-submodules=none",
        ),
        "Uncommitted or untracked files",
    )


def expected_branch(path):
    default = git(path, "for-each-ref", "--format=%(symref)", "refs/remotes/origin/HEAD")
    if default.startswith("refs/remotes/origin/"):
        return default.removeprefix("refs/remotes/origin/")
    names = git(
        path, "branch", "--format=%(refname:short)", "--list", "main", "master"
    ).splitlines()
    require(len(names) == 1, "No unambiguous default branch. Specify --branch NAME.")
    return names[0]


def check(project, branch):
    path = project.root
    require(next(registrations(path))[0] == path, "Expected a primary checkout")
    current = git(path, "branch", "--show-current")
    expected = branch or expected_branch(path)
    require(
        current and expected == current, f"On {current or 'detached HEAD'}, expected {expected}"
    )
    idle_git(path)
    clean_files(path)
    return current, git(path, "rev-parse", "--verify", "HEAD")


def upstream(path, branch):
    info = git(
        path,
        "for-each-ref",
        "--format=%(upstream:remotename)%00%(upstream:remoteref)%00%(upstream)",
        f"refs/heads/{branch}",
    ).split("\0")
    require(len(info) == 3, "Cannot determine an upstream")
    remote, source, target = info
    require(
        remote
        and remote != "."
        and not remote.startswith("-")
        and source == f"refs/heads/{branch}"
        and target == f"refs/remotes/{remote}/{branch}",
        f"Expected a same-name remote tracking branch for {branch}.",
    )
    return remote, source, target


def synchronize(project, branch, apply):
    path = project.root
    current, before = check(project, branch)
    remote, source, target = upstream(path, current)
    if not apply:
        return f"Preview: fetch {remote}, fast-forward {current} only. Use --apply."
    git(
        path,
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "--no-prune",
        remote,
        f"{source}:{target}",
        timeout=180,
    )
    require(
        check(project, branch) == (current, before)
        and upstream(path, current) == (remote, source, target),
        "Checkout changed during fetch. No merge attempted.",
    )
    tip = git(path, "rev-parse", "--verify", target)
    if tip == before:
        return f"{current} up to date"
    require(
        git(path, "merge-base", before, tip) == before, "Ahead or diverged. No merge attempted."
    )
    git(path, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", tip, timeout=180)
    return f"{current} {before[:8]} → {tip[:8]}"


def references(projects, branch, sync, apply):
    failed = False
    for project in projects:
        try:
            if sync:
                message = synchronize(project, branch, apply)
            else:
                name, head = check(project, branch)
                message = f"clean  {name}  {head[:8]}"
            print(label(project.root), label(message))
        except (TrioError, OSError, subprocess.SubprocessError) as error:
            failed = True
            print(label(project.root), "BLOCKED", label(error))
    require(not failed, "Reference checkout checks failed.")


def diagnose(projects, errors):
    issues = list(errors)
    known_paths = set()
    for project in projects:
        try:
            registered = dict(registrations(project.root))
            for path, meta in registered.items():
                if "prunable" in meta or not path.is_dir():
                    issues.append(f"Stale registration: {path}")
            trees = managed(project)
            entries = records(project)
            for path, tree in trees.items():
                if path in known_paths:
                    issues.append(f"Multiple owners of {path}")
                known_paths.add(path)
                if tree.base and (
                    len(tree.base) not in (40, 64)
                    or any(c not in "0123456789abcdef" for c in tree.base)
                ):
                    issues.append(f"Invalid saved diff base: {path}")
                if path not in registered:
                    if not (
                        entries.get(tree.key, {}).get("prepared") and not os.path.lexists(path)
                    ):
                        issues.append(f"Missing Git registration: {path}")
                else:
                    try:
                        tree.verify()
                    except (OSError, TrioError) as e:
                        issues.append(str(e))
                if tree.link and (
                    not tree.link.is_symlink()
                    or not path.exists()
                    or os.readlink(tree.link) != str(path)
                ):
                    issues.append(f"Broken compatibility link: {tree.link}")
            for engine in ENGINES:
                for task in project.tasks(engine):
                    task.data()
            if (project.folder / "trust.json").exists() and not project.full:
                issues.append(f"Unexpected local trust settings: {project.root}")
        except (
            OSError,
            KeyError,
            TypeError,
            ValueError,
            TrioError,
            subprocess.SubprocessError,
        ) as e:
            issues.append(f"{project.root}: {e}")
    for tool in TOOLS:
        base = root() / tool / "worktrees"
        if base.resolve() != base:
            issues.append(f"Redirected workspace: {base}")
            continue
        if base.exists() and not base.is_dir():
            issues.append(f"Expected a directory: {base}")
            continue
        for folder in base.glob("*"):
            if folder.is_symlink() or not folder.is_dir():
                issues.append(f"Unexpected task directory: {folder}")
                continue
            for path in folder.iterdir():
                if path.is_symlink() or path not in known_paths:
                    issues.append(f"Orphaned or redirected worktree: {path}")
    for issue in issues:
        print("!", label(issue))
    require(not issues, f"{len(issues)} workspace issue(s). No changes made.")
    print(f"OK  {len(projects)} repos · {len(known_paths)} managed paths")
