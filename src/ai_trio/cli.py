"""Public entry points for the CLI and Herdr's program menu."""

import argparse
import os
import shutil
import subprocess
import sys
import uuid
from importlib.metadata import version

from . import herdr, relay, sessions
from .project import ENGINES, ROLES, Project, Task, TrioError, capture, lock, require, write
from .setup import integrations

COMMANDS = (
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


def check_tools(engines):
    errors = []
    for engine in ("git", "hc", "herdr-app", *engines):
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
    print(f"{task.engine} / {task.name}  {task.project.root}")
    path = task.worktree
    if path.is_dir():
        print("Worker checkout:", path)
    if task.engine == "cursor":
        print("New launches use Cursor Agent's configured model and permissions.")
    else:
        permissions = "Full Access" if task.project.full else "standard permissions"
        efforts = ", ".join(f"{role}={sessions.ROLE_EFFORT[role]}" for role in ROLES)
        print(f"New launches: {permissions} | reasoning effort: {efforts}")
    registered = (
        {item.get("sessionId") for item in sessions.claude_registry()}
        if task.engine == "claude"
        else set()
    )
    for role in ROLES:
        state = "open" if role in live else "closed"
        if task.engine == "claude" and state == "open" and roles.get(role) not in registered:
            state = "starting (check native prompts)"
        print(f"  {task.prefix}-{role}  {state}  {roles.get(role, 'unregistered')}")


def invoke_internal(args):
    require(len(args) == 8, "Invalid internal invocation.")
    action, root, engine, name, arg, state, key, profile = args
    os.environ["AI_TRIO_HOME"] = state
    project = Project.discover(root)
    require(
        project.key == key and str(sessions.profile(engine)) == profile,
        "Checkout or agent profile changed. Check your Herdr environment.",
    )
    task = Task(project, engine, name)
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
        description="Open or restore three interactive sessions in a Git checkout.",
        epilog="Commands: " + ", ".join(COMMANDS[:-1]) + ". See the README for examples.",
        allow_abbrev=False,
    )
    parser.add_argument("words", nargs="*", metavar="TASK")
    parser.add_argument("--version", action="version", version=version("ai-trio"))
    engines = parser.add_mutually_exclusive_group()
    for engine in ENGINES:
        engines.add_argument("--" + engine, dest="engine", action="store_const", const=engine)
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
    if command in ("setup", "uninstall"):
        return integrations(command == "uninstall", reviews=opts.reviews)
    if command == "doctor":
        return check_tools([opts.engine or "codex"])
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
        for engine in [opts.engine] if opts.engine else ENGINES:
            for task in project.tasks(engine):
                print(engine, task.name, ", ".join(sorted(sessions.running(task))) or "closed")
        return
    engine = opts.engine or "codex"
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
            engine, name = task.engine, task.name
        else:
            require(
                command == "ensure" and engine == "codex" and os.getenv("CODEX_THREAD_ID"),
                "No registered role. Start or restore a trio by name.",
            )
            adopt = os.environ["CODEX_THREAD_ID"]
            name = name or "task-" + adopt[-8:]
    if command == "menu":
        name = "task-" + uuid.uuid4().hex[:8]
    task = Task(project, engine, name or "default")
    if command == "status":
        return status(task)
    if command == "workspace":
        print(task.workspace())
        return
    for exe in ("herdr-app", "hc", "cursor-agent" if engine == "cursor" else engine):
        require(shutil.which(exe), f"Missing {exe}. Run ai-trio doctor --{engine}.")
    if engine == "cursor":
        from .cursor import check_login

        check_login(task, menu=command == "menu")
    with lock(project.folder / "lock"):
        if command == "repair":
            require(task.path.exists(), "No such saved task.")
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
