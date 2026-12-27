"""Select the three CLIs without taking commands or permission flags from a repo."""

import os
import tomllib
from pathlib import Path

from .project import ENGINES, ROLES, Project, Task, Team, TrioError, require

EXAMPLE = """planner = "cursor"
worker = "codex"
reviewer = "claude"
"""
ALIASES = {"cursor-agent": "cursor", "claude-code": "claude", "claude code": "claude"}


def user_file():
    base = os.getenv("XDG_CONFIG_HOME")
    folder = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return folder / "ai-trio" / "config.toml"


def project_file(project):
    return project.root / ".ai-trio.toml"


def init(personal=False):
    if personal:
        path = user_file()
    else:
        try:
            path = project_file(Project.discover())
        except TrioError:
            raise TrioError(
                "Run ai-trio init inside a Git checkout, or ai-trio init --global for all projects."
            ) from None
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(EXAMPLE)
    except FileExistsError:
        raise TrioError(f"{path} already exists. Edit it or run ai-trio config.") from None
    print(f"Created {path}\n\n{EXAMPLE}")
    print("Run ai-trio doctor to check the CLIs, then ai-trio my-task to launch.")


def load(project=None):
    if project is None:
        try:
            project = Project.discover()
        except TrioError:
            pass  # config and doctor can also run outside Git
    paths = [user_file()]
    if project:
        paths.insert(0, project_file(project))
    for path in paths:
        if not os.path.lexists(path):
            continue
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size <= 16384,
            f"Expected a small regular file at {path}.",
        )
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise TrioError(f"{path}: {error}") from None
        unknown = set(data) - set(ROLES)
        require(
            not unknown,
            f"{path}: unknown key {', '.join(sorted(unknown))}. Use planner, worker and reviewer.",
        )
        result = {}
        for role in ROLES:
            value = data.get(role)
            key = value.strip().lower() if isinstance(value, str) else ""
            result[role] = ALIASES.get(key, key)
            require(
                result[role] in ENGINES, f'{path}: set {role} to "codex", "claude" or "cursor".'
            )
        return Team(**result), path
    return Team.single("codex"), None


def show():
    team, path = load()
    print(path or "Built-in defaults. Run ai-trio init to create .ai-trio.toml.")
    for role, engine in team._asdict().items():
        print(f'{role} = "{engine}"')


def select(project, name, override=None):
    """Use the saved assignments for existing tasks, even after config changes."""
    if override:
        task = Task(project, override, name)
        require(
            not task.mixed,
            f"{name} already has a mixed team. Run {task.resume_command} or use a new name.",
        )
        return task
    tasks = [Task(project, engine, name) for engine in ENGINES]
    pinned = [t for t in tasks if t.configured]
    require(len(pinned) <= 1, "Ambiguous saved team. Check ai-trio list.")
    if pinned:
        return pinned[0]
    team, path = load(project)
    existing = next(t for t in tasks if t.engine == team.worker)
    if existing.path.exists() or not path:
        require(
            existing.team == team,
            f"{name} already uses {existing.engine}. Run {existing.resume_command} or use a new name for this team.",
        )
        return existing
    return Task(project, team.worker, name, team)
