"""Public entry points for the CLI and Herdr's program menu."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
import uuid
from importlib.metadata import version
from pathlib import Path

from . import config, herdr, relay, sessions
from .project import ENGINES, ROLES, Project, Task, TrioError, capture, lock, require, write
from .setup import integrations

COMMANDS = (
    "init",
    "config",
    "ws",
    "setup",
    "uninstall",
    "doctor",
    "trust",
    "list",
    "status",
    "repair",
    "workspace",
    "whoami",
    "send",
    "ensure",
    "review",
    "annotate",
    "menu",
)


QUICK_START = f"""Quick start
  ai-trio init           Create .ai-trio.toml at the Git root without opening tabs
  ai-trio init --global  Create a personal default across projects
  ai-trio config         Show the effective file and role assignments
  ai-trio doctor         Check the selected CLIs and launcher paths
  ai-trio my-task        Open or resume a trio in Herdr
  ai-trio ws --help      Explore workspace commands

Starter file
{textwrap.indent(config.EXAMPLE.rstrip(), "  ")}

Without a config file, all three roles use Codex."""


def check_launchers():
    """Compare paths only. An older CLI may launch sessions for unknown commands."""
    folder = Path(sys.executable).parent
    for name in ("ai-trio", "ai-trio-launch"):
        installed = folder / name
        active = shutil.which(name)
        if not installed.is_file() or (active and installed.samefile(active)):
            continue
        location = f"points to {active}" if active else "is missing from PATH"
        print(
            f"Warning: {name} {location}. This installation uses {installed}.\n"
            f"Run {shlex.quote(str(installed))} --help to check this copy.",
            file=sys.stderr,
        )


def check_tools(engines):
    check_launchers()
    errors = []
    for engine in ("git", "hc", "herdr-app", *dict.fromkeys(engines)):
        program = "cursor-agent" if engine == "cursor" else engine
        try:
            print(capture(program, "--version").splitlines()[0])
            if program == "codex":
                help_text = capture(program, "--help")
                if not all(
                    flag in help_text
                    for flag in ("queue", "--no-daemon", "--sandbox", "--ask-for-approval")
                ):
                    errors.append("Codex needs queue, --no-daemon and permission flags.")
            if engine == "cursor" and "ACP" not in capture(program, "acp", "--help"):
                errors.append("Cursor Agent needs ACP support.")
            if program == "claude":
                help_text = capture(program, "--help")
                if not all(
                    flag in help_text
                    for flag in (
                        "--session-id",
                        "--resume",
                        "--permission-mode",
                        "--effort",
                        "--append-system-prompt",
                    )
                ):
                    errors.append("Claude Code lacks the required session flags.")
        except (OSError, TrioError):
            errors.append(f"Missing or unavailable executable: {program}")
    require(not errors, "\n".join(errors))
    print("CLI checks passed. Check sign-in and native first-run prompts in each agent.")


def status(task):
    roles = task.data()
    require(task.path.exists(), f"No saved {task.engine} trio named {task.name} in this checkout.")
    live = sessions.running(task)
    print(f"{task.name}  {task.project.root}")
    print(task.team.summary())
    path = task.worktree
    if path.is_dir():
        print("Worker checkout:", path)
    if "cursor" in task.team:
        print("Cursor Agent uses its own model and permissions.")
    if any(engine != "cursor" for engine in task.team):
        permissions = "Full Access" if task.project.full else "standard permissions"
        efforts = ", ".join(
            f"{r}={sessions.ROLE_EFFORT[r]}" for r in ROLES if task.agent(r) != "cursor"
        )
        print(f"New launches: {permissions} | reasoning effort: {efforts}")
    registered = (
        {item.get("sessionId") for item in sessions.claude_registry()}
        if "claude" in task.team
        else set()
    )
    for role in ROLES:
        state = "open" if role in live else "closed"
        if task.agent(role) == "claude" and state == "open" and roles.get(role) not in registered:
            state = "starting (check native prompts)"
        print(f"  {task.prefix}-{role}  {state}  {roles.get(role, 'unregistered')}")


def invoke_internal(args):
    require(len(args) == 8, "Invalid internal invocation.")
    action, root, engine, name, arg, state, key, profile = args
    os.environ["AI_TRIO_HOME"] = state
    project = Project.discover(root)
    task = Task(project, engine, name)
    require(
        project.key == key and sessions.profile_key(task) == profile,
        "Checkout or agent profile changed. Check your Herdr environment.",
    )
    if action == "_feedback":
        from .review import feedback

        return feedback(task, arg)
    if action == "_relay":
        return relay.serve(task)
    if action == "_open":
        sessions.launch(task, arg)
    else:
        with lock(project.folder / "lock"):
            herdr.finish_menu(task, arg)


def parse(args):
    parser = argparse.ArgumentParser(
        prog="ai-trio",
        description="Choose a CLI for each role. Open or restore three sessions in Herdr.\n\n"
        + QUICK_START,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Commands\n" + textwrap.indent(textwrap.fill(", ".join(COMMANDS[:-1])), "  "),
        allow_abbrev=False,
    )
    parser.add_argument("words", nargs="*", metavar="TASK")
    parser.add_argument("--version", action="version", version=version("ai-trio"))
    engines = parser.add_mutually_exclusive_group()
    for engine in ENGINES:
        engines.add_argument(
            "--" + engine,
            dest="engine",
            action="store_const",
            const=engine,
            help=f"Use {engine} for all three roles.",
        )
    parser.add_argument(
        "--global",
        dest="personal",
        action="store_true",
        help="With init, create your personal config instead of a repo file.",
    )
    parser.add_argument(
        "--reviews",
        action="store_true",
        help="With setup, install the optional Herdr review palette and keys.",
    )
    parser.add_argument("--tabs", action="store_true", help="Use one Herdr tab per role.")
    parser.add_argument(
        "--herdr", action="store_true", help="Explicitly use the default Herdr layout."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--full-access",
        action="store_true",
        help="With trust, opt this checkout into unrestricted execution.",
    )
    mode.add_argument(
        "--standard", action="store_true", help="With trust, restore standard launches."
    )
    options = parser.parse_intermixed_args(args)
    words = options.words
    command = words.pop(0) if words and words[0] in COMMANDS else "start"
    if (
        len(words) > 1
        or words
        and command not in ("start", "ensure", "send", "repair", "status", "workspace")
    ):
        parser.error("Unexpected arguments.")
    if (options.full_access or options.standard) and command != "trust":
        parser.error("Use ai-trio trust --full-access or ai-trio trust --standard.")
    if options.reviews and command != "setup":
        parser.error("Use ai-trio setup --reviews.")
    if options.personal and command != "init":
        parser.error("Use ai-trio init --global.")
    if command in ("init", "config") and options.engine:
        parser.error("Use engine flags when launching a task.")
    if command == "send" and (not words or words[0] not in ROLES):
        parser.error("Use ai-trio send ROLE with a message on standard input.")
    return command, words[0] if words else None, options


def run(args):
    if os.name != "posix":
        raise TrioError("This release needs macOS or Linux with Herdr Desktop.")
    if args[:1] == ["ws"]:
        from .ws.cli import run as workspace_command

        return workspace_command(args[1:])
    if args[:1] in (["annotate"], ["review"]):
        from .review import run as review_command

        return review_command(args)
    if args[:1] in (["_open"], ["_finish"], ["_relay"], ["_feedback"]):
        return invoke_internal(args)
    command, name, opts = parse(args)
    if command in ("review", "annotate"):
        raise TrioError("Put the review or annotate command before its options.")
    if command == "init":
        return config.init(opts.personal)
    if command == "config":
        return config.show()
    if command in ("setup", "uninstall"):
        return integrations(command == "uninstall", reviews=opts.reviews)
    if command == "doctor":
        if opts.engine:
            return check_tools([opts.engine])
        team, _ = config.load()
        print(team.summary())
        return check_tools(team)
    peer_command = command in ("whoami", "send", "ensure", "workspace")
    project = Project.discover(os.getenv("AI_TRIO_ROOT") if peer_command else None)
    if command == "trust":
        with lock(project.folder / "lock"):
            if opts.full_access or opts.standard:
                project.set_full(opts.full_access)
        print(
            project.root,
            "—",
            "Full Access" if project.full else "standard permissions",
            "for new Codex and Claude Code launches. Cursor uses its own policy.",
        )
        print("Open sessions keep their current permissions.")
        return
    if command == "list":
        for task in project.tasks():
            if not opts.engine or opts.engine in task.team:
                print(
                    task.name,
                    task.team.summary(),
                    ", ".join(sorted(sessions.running(task))) or "closed",
                )
        return
    task = None
    adopt = None
    if command in ("whoami", "send", "ensure") or (command == "workspace" and not name):
        me = sessions.identify(project)
        if me:
            task, role = me
            require(
                command != "ensure" or not name or name == task.name,
                "Already registered under a different task.",
            )
            if command == "whoami":
                print("This session is", task.prefix + "-" + role)
                return status(task)
            if command == "send":
                relay.submit(task, role, name, sys.stdin.read(24001))
                print("Queued. Wait for the recipient to confirm delivery.")
                return
            if command == "workspace":
                require(role == "worker", "Only Worker prepares the implementation worktree.")
                print(task.workspace())
                return
            require(role == "planner", "Only Planner restores this trio.")
        else:
            require(
                command == "ensure"
                and opts.engine in (None, "codex")
                and os.getenv("CODEX_THREAD_ID"),
                "No registered role. Start or restore a trio by name.",
            )
            adopt = os.environ["CODEX_THREAD_ID"]
            name = name or "task-" + adopt[-8:]
    if command == "menu":
        name = "task-" + uuid.uuid4().hex[:8]
    if task is None:
        task = config.select(project, name or "default", opts.engine)
    require(
        not adopt or task.team.planner == "codex",
        "Only a Codex Planner can adopt a Codex session. Start the configured trio from a shell.",
    )
    if command == "status":
        return status(task)
    if command == "workspace":
        print(task.workspace())
        return
    if command == "repair":
        require(task.path.exists(), "No such saved task.")
    print(task.team.summary(), flush=True)
    tools = ["herdr-app", "hc", *("cursor-agent" if e == "cursor" else e for e in task.team)]
    missing = [exe for exe in dict.fromkeys(tools) if not shutil.which(exe)]
    require(not missing, f"Missing {', '.join(missing)}. Run ai-trio doctor.")
    if "cursor" in task.team:
        from .cursor import check_login

        check_login(task, menu=command == "menu")
    with lock(project.folder / "lock"):
        herdr.start(project.root)
        if command == "menu":
            on_ready = herdr.launch_menu(task)
        else:
            if adopt:
                binding = herdr.adopted_terminal(adopt, project)
                print("Reusing the current Codex planner with its existing permissions.")
            sessions.prepare(task, adopt)
            if adopt:
                write(herdr.adopted_path(task), binding)
            herdr.open_roles(task, opts.tabs)
            status(task)
            print("Send your request to Planner.")
    if command == "menu":
        sessions.launch(task, "planner", on_ready=on_ready)


def main():
    try:
        run(sys.argv[1:])
    except (TrioError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"ai-trio: {error}")
