"""Manage agent worktrees across Git repositories. Herdr is optional."""

import argparse
import math
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from .. import config
from ..project import TrioError, require
from . import health, lifecycle, view
from .store import TOOLS, create, directory, known, reference, root


def parse(args):
    parser = argparse.ArgumentParser(prog="aiws", description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=version("ai-trio"))
    sub = parser.add_subparsers(dest="op")

    def command(name, help):
        return sub.add_parser(name, help=help, description=help, allow_abbrev=False)

    command("list", "Show worktrees across known repositories (default)")
    command("root", "Print the portable workspace root")
    command("path", "Print one worktree path").add_argument("task")
    for op in ("prepare", "scratch"):
        p = command(
            op,
            "Reserve a path for git worktree add"
            if op == "prepare"
            else "Get a task scratch directory",
        )
        p.add_argument("tool", choices=TOOLS)
        p.add_argument("task")
    p = command("mon", "Refresh a live agent dashboard. Ctrl-C exits.")
    p.add_argument("--once", action="store_true", help="Print a single snapshot")
    p.add_argument("--interval", type=float, default=3, metavar="SECONDS")
    p = command("diff", "Browse changed files, or print a patch when piped")
    p.add_argument("task", nargs="?", help="One task, TOOL/TASK/REPO or path")
    p.add_argument("--plain", action="store_true", help="Skip interactive selection")
    p = command("new", "Create or reuse task worktrees. Start detached unless --branch is given.")
    p.add_argument("task")
    p.add_argument("repos", nargs="*", metavar="REPO", help="Git paths, default current checkout")
    p.add_argument(
        "--tool",
        choices=TOOLS,
        default=os.getenv("AI_TRIO_WORKER") or os.getenv("AI_TRIO_ENGINE"),
        help="Worker CLI. Defaults to the saved task or configured Worker.",
    )
    p.add_argument("--branch", help="Create this new branch in each repository")
    for op, info in [
        ("check", "Check primary checkout cleanliness and default branch"),
        ("sync", "Preview fast-forward updates of clean reference checkouts"),
    ]:
        p = command(op, info)
        p.add_argument(
            "repos", nargs="*", metavar="REPO", help="Git paths, default current checkout"
        )
        p.add_argument("--all", action="store_true", help="Use all known reference repositories")
        p.add_argument("--branch", help="Expected default branch")
        if op == "sync":
            p.add_argument("--apply", action="store_true", help="Fetch and fast-forward")
    command(
        "doctor", "Report stale registrations, broken links and workspace configuration problems"
    )
    p = command("clean", "Preview removal of one unused, clean managed worktree")
    p.add_argument("task", help="Use TOOL/TASK/REPO to apply")
    p.add_argument("--apply", action="store_true", help="Remove the worktree and retain branches")
    p = command("collect", "Preview moving known agent worktrees, preserving old paths with links")
    p.add_argument("--from", dest="source", type=Path, help="One external linked checkout")
    p.add_argument("--tool", choices=TOOLS)
    p.add_argument("--task")
    p.add_argument("--apply", action="store_true", help="Move eligible worktrees")
    return parser.parse_args(args)


def scope():
    results = list(known())
    projects = [p for p, _ in results if p]
    errors = [e for _, e in results if e]
    try:
        current = reference(Path.cwd())
    except TrioError:
        current = None
    if current and current not in projects:
        projects.append(current)
    return projects, errors


def run(args):
    opts = parse(args)
    op = opts.op
    require(os.name == "posix", "aiws needs macOS or Linux.")
    if op == "root":
        print(root())
        return
    if op == "scratch":
        path = directory(opts.tool, opts.task, "scratch")
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        print(path)
        return
    if op in ("new", "prepare", "check", "sync"):
        repos = getattr(opts, "repos", [])
        if getattr(opts, "all", False):
            require(not repos, "Specify paths or --all.")
            projects, errors = scope()
            require(not errors, "Resolve workspace errors with aiws doctor before using --all.")
            require(projects, "No reference repositories. Specify a Git checkout.")
            projects = list(dict.fromkeys(reference(p.root) for p in projects))
        else:
            projects = list(dict.fromkeys(reference(p) for p in repos or [Path.cwd()]))
        if op in ("check", "sync"):
            return health.references(
                projects, opts.branch, op == "sync", getattr(opts, "apply", False)
            )
        if op == "new" and not opts.tool:
            workers = {config.select(p, opts.task).team.worker for p in projects}
            require(len(workers) == 1, "These repositories use different Workers. Choose --tool.")
            opts.tool = workers.pop()
        for path in create(
            projects, opts.tool, opts.task, getattr(opts, "branch", None), op == "prepare"
        ):
            print(path)
        return

    if op == "mon":
        require(
            math.isfinite(opts.interval) and opts.interval >= 0.5,
            "Use an interval of at least 0.5 seconds.",
        )
        return view.monitor(scope, opts.interval, opts.once)
    projects, errors = scope()
    if op == "doctor":
        return health.diagnose(projects, errors)
    if errors:
        print("Some repositories are unavailable. Run aiws doctor.", file=sys.stderr)
    if op == "diff":
        return view.diff(view.inventory(projects), opts.task, opts.plain)
    if op == "path":
        print(view.select(view.inventory(projects), opts.task).path)
    elif op == "clean":
        lifecycle.clean(projects, opts.task, opts.apply)
    elif op == "collect":
        source = opts.source.resolve() if opts.source else None
        if source:
            projects = [reference(source)]
        lifecycle.collect(projects, source, opts.tool, opts.task, opts.apply)
    else:
        print(view.overview(projects))


def main():
    try:
        run(sys.argv[1:])
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)
    except (TrioError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"aiws: {view.label(error)}")
