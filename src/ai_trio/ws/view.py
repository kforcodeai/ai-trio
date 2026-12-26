"""Terminal views. No alternate screen or prompts when output is redirected."""

import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .. import sessions
from ..project import ENGINES, ROLES, Task, TrioError, git, require
from .store import Tree, managed, registrations, root


def safe(text):
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in text)


def label(text):
    return safe(str(text)).replace("\n", r"\n").replace("\t", r"\t")


def inventory(projects):
    # A linked checkout can itself be the origin of a trio. Only list each Git tree once.
    owned = {}
    for project in projects:
        for path, tree in managed(project).items():
            require(path not in owned, f"Multiple owners of {path}. Check local state.")
            owned[path] = tree
    trees = {}
    for project in projects:
        for path, meta in list(registrations(project.root))[1:]:
            if "prunable" in meta or not path.is_dir():
                continue
            trees[path] = owned.get(path) or Tree(project, "outside", path.name, path)
    return sorted(trees.values(), key=lambda t: (t.label, t.path))


def matches(trees, key):
    return [t for t in trees if key in (t.name, t.key, t.label, str(t.path))]


def select(trees, key):
    found = matches(trees, key)
    require(len(found) == 1, "Choose one exact TOOL/TASK/REPO or path. Run aiws to list worktrees.")
    return found[0]


def describe(tree):
    try:
        tree.verify()
        head = git(tree.path, "rev-parse", "--short", "HEAD")
        branch = git(tree.path, "branch", "--show-current") or "detached"
        files = git(
            tree.path,
            "status",
            "--porcelain=v1",
            "--no-renames",
            "-z",
            "--untracked-files=normal",
            "--ignore-submodules=none",
        )
        count = files.count(chr(0))
        status = f"{count} modified" if count else "clean"
        return head, branch, status
    except (OSError, TrioError, subprocess.SubprocessError):
        return "-", "-", "check!"


def roles(task):
    if not task.path.exists():
        return "—"
    try:
        active = sessions.running(task)
        return " ".join(r[0].upper() if r in active else "·" for r in ROLES)
    except (TrioError, OSError, KeyError, ValueError, subprocess.SubprocessError):
        return "check!"


def table(rows):
    widths = [max(map(len, column)) for column in zip(*rows)]
    return "\n".join(
        "  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows
    )


def overview(projects, monitor=False):
    rows = [["TOOL / TASK / REPO", "FILES", "COMMIT", "BRANCH"]]
    if monitor:
        rows[0].insert(1, "P W R")
    trees = inventory(projects)
    with ThreadPoolExecutor(max_workers=5) as pool:
        for tree, (head, branch, status) in zip(trees, pool.map(describe, trees)):
            name = tree.label if tree.tool != "outside" else f"outside  {tree.path}"
            row = [label(name), status, head, label(branch)]
            if monitor:
                task = Task(tree.project, tree.tool, tree.name) if tree.tool in ENGINES else None
                row.insert(1, roles(task) if task else "—")
            rows.append(row)
    if monitor:
        seen = {(t.project, t.tool, t.name) for t in trees}
        for p in projects:
            for engine in ENGINES:
                for task in p.tasks(engine):
                    if (p, engine, task.name) not in seen:
                        rows.append(
                            [
                                label(f"{engine}/{task.name}/{p.root.name}"),
                                roles(task),
                                "no tree",
                                "—",
                                "—",
                            ]
                        )
    title = f"aiws  {label(root())}  ·  {len(projects)} repos  ·  {len(trees)} worktrees"
    if monitor:
        title = f"aiws  {datetime.now():%H:%M:%S}  ·  {len(trees)} worktrees  ·  Planner / Worker / Reviewer"
    hint = "aiws new TASK  ·  aiws diff  ·  aiws doctor"
    if monitor:
        hint = "Letter = open   · = closed   — = no trio    Ctrl-C to exit"
    if len(rows) == 1:
        return f"{title}\n\nNo worktrees yet. Run aiws new TASK inside a repository."
    return f"{title}\n\n{table(rows)}\n\n{hint}"


def monitor(scope, interval, once):
    def refresh():
        projects, errors = scope()
        return overview(projects, True) + (
            "\nRun aiws doctor to inspect unavailable checkouts." if errors else ""
        )

    if once or not sys.stdout.isatty():
        print(refresh())
        return
    try:
        print("\033[?1049h\033[?25l", end="")
        while True:
            frame = refresh()
            print("\033[H\033[2J" + frame, flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        print("\033[?25h\033[?1049l", end="", flush=True)


def choose(prompt, options):
    for i, entry in enumerate(options, 1):
        print(f"  {i:>2}  {label(entry)}")
    while True:
        try:
            result = input(prompt + " [number, q to quit] ").strip()
        except EOFError:
            return None
        if result in ("q", ""):
            return None
        if result.isdecimal() and 1 <= int(result) <= len(options):
            return int(result) - 1


def show_patch(tree, base, name, untracked):
    if name in untracked:
        path = tree.path / name
        require(path.parent.resolve() == path.parent, "Path changed during review.")
        if path.is_symlink():
            patch = "Symlink → " + label(os.readlink(path))
        elif not path.is_file() or path.stat().st_size > 1024 * 1024:
            patch = "Directory, special file or file larger than 1 MiB. Inspect locally."
        else:
            data = path.read_bytes()
            patch = (
                "Binary file"
                if b"\x00" in data
                else "\n".join("+" + line for line in data.decode(errors="replace").splitlines())
            )
    else:
        patch = git(
            tree.path,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            base,
            "--",
            name,
        )
    text = safe(patch) + "\n"
    if "NO_COLOR" not in os.environ and os.getenv("TERM") != "dumb":
        colors = {"+": "32", "-": "31", "@": "36"}
        text = "".join(
            f"\033[{colors[line[0]]}m{line}\033[0m" if line[0] in colors else line
            for line in text.splitlines(keepends=True)
        )
    if shutil.which("less"):
        subprocess.run(
            ["less", "-RFX"],
            check=False,
            input=text,
            text=True,
            env=dict(os.environ, LESSSECURE="1", LESS=""),
        )
    else:
        print(text, end="")


def diff(trees, key, plain):
    interactive = not plain and sys.stdin.isatty() and sys.stdout.isatty()
    if key:
        trees = matches(trees, key)
    require(trees, "No matching worktrees. Run aiws to see task names.")
    if interactive and len(trees) > 1:
        i = choose("Worktree", [t.label if t.tool != "outside" else t.path for t in trees])
        if i is None:
            return
        trees = [trees[i]]
    for tree in trees:
        tree.verify()
        base = tree.base or "HEAD"
        require(
            base == "HEAD"
            or (len(base) in (40, 64) and all(c in "0123456789abcdef" for c in base)),
            "Invalid saved diff base.",
        )
        print(
            f"\n{label(tree.path if tree.tool == 'outside' else tree.label)}  {base[:10]} → working tree"
        )
        untracked = set(
            git(tree.path, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
        ) - {""}
        if not interactive:
            patch = git(
                tree.path,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--no-color",
                base,
                "--",
            )
            if patch:
                print(safe(patch))
            for name in sorted(untracked):
                print("?? " + label(name))
            if not patch and not untracked:
                print("No changes relative to the base.")
            continue
        changed = git(
            tree.path,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--numstat",
            "-z",
            base,
            "--",
        ).split("\0")
        summary = {}
        for item in changed:
            if item:
                plus, minus, name = item.split("\t", 2)
                summary[name] = "binary" if plus == "-" else f"+{plus} -{minus}"
        names = sorted((set(summary) | untracked) - {""})
        if not names:
            print("No changes relative to the base.")
        else:
            while True:
                i = choose("File", [f"{summary.get(n, '??'):<11} {n}" for n in names])
                if i is None:
                    break
                show_patch(tree, base, names[i], untracked)
