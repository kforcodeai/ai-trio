"""Native Herdr layout and terminal identity checks."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import relay, sessions
from .project import ROLES, TrioError, capture, home, read, require


def app(*args):
    return json.loads(capture("herdr-app", *args) or "{}")


def core(method, **params):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    reply = json.loads(capture("hc", "connect", input=json.dumps(request) + "\n"))
    require("result" in reply, f"Herdr core failed on {method}. Run ai-trio doctor.")
    return reply["result"]


def command(action, **params):
    result = app("do", action, json.dumps(params))
    require(result.get("ok", True), f"Herdr declined {action}.")
    return result


def wait_for(check, message, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.15)
    raise TrioError(message)


def background(args, root, log=subprocess.DEVNULL):
    return subprocess.Popen(
        args, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
    )


def start(root):
    def ready():
        try:
            return "spaces" in app("ls")
        except TrioError:
            return False

    if not ready():
        background(["herdr-app"], root)
        wait_for(ready, "Open Herdr and retry.", timeout=20)


def config():
    return Path(os.getenv("HERDR_APP_HOME") or Path.home() / ".config/herdr-app").expanduser()


def internal(task, operation, arg):
    # Isolated Python prevents a module in the current checkout shadowing this package.
    return [
        sys.executable,
        "-I",
        "-m",
        "ai_trio",
        operation,
        str(task.project.root),
        task.engine,
        task.name,
        arg,
        str(home()),
        task.project.key,
        sessions.profile_key(task),
    ]


def terminals():
    return {
        t["address"]: t
        for t in core("terminal.list")["terminals"]
        if t.get("state") == "live" and "/" not in t["address"]
    }


def adopted_path(task):
    return task.path.with_suffix(".planner")


def adopted_terminal(uid, project):
    require(sessions.codex_open(uid), "No local Codex writer.")
    pids = []
    if shutil.which("lsof"):
        path = sessions.profile("codex") / "thread-writer-locks" / (uid + ".lock")
        result = subprocess.run(
            ["lsof", "-nP", "-t", path], check=False, capture_output=True, text=True, timeout=8
        )
        pids = result.stdout.split()
    found = []
    for address, term in terminals().items():
        fg = term.get("foreground") or {}
        if fg.get("name") != "codex" or fg.get("cwd") != str(project.root):
            continue
        args = fg.get("argv") or []
        if pids == [str(fg["pid"])] or ("resume" in args and uid in args):
            found.append(
                {"address": address, "pid": fg["pid"], "created": term["created_ms"], "uid": uid}
            )
    require(
        len(found) == 1,
        "Cannot verify a unique local Herdr planner. Start Codex with --no-daemon in the Git root.",
    )
    return found[0]


def locate(task, snapshot=None):
    """Resolve live roles by UUID or a verified adopted writer, never by display title."""
    ids = task.data()
    found = {}
    link = adopted_path(task)
    adopted = read(link) if link.exists() else {}
    registry = (
        {int(c["pid"]): c.get("sessionId") for c in sessions.claude_registry()}
        if "claude" in task.team
        else {}
    )
    if "cursor" in task.team:
        from .cursor import processes

        pids = processes(task)
    for address, term in (terminals() if snapshot is None else snapshot).items():
        fg = term.get("foreground") or {}
        args = fg.get("argv") or []
        if not args:
            continue
        for role, uid in ids.items():
            if task.agent(role) == "codex":
                if fg.get("name") != "codex":
                    continue
                owner = {
                    "address": address,
                    "pid": fg.get("pid"),
                    "created": term["created_ms"],
                    "uid": uid,
                }
                match = ["resume", uid] in (args[1:3], args[2:4]) or (
                    role == "planner" and owner == adopted
                )
            elif task.agent(role) == "cursor":
                match = role in pids and pids[role] == fg.get("pid")
            else:
                match = registry.get(fg.get("pid")) == uid or (
                    Path(args[0]).name == "claude"
                    and args[1:3] in (["--resume", uid], ["--session-id", uid])
                )
            if match:
                require(role not in found, f"Duplicate live {role}. Resolve the conflict first.")
                found[role] = address
    return found


def send_claude(task, role, message):
    """Deliver to a registered, idle Claude session. Never answer a native dialog."""
    from .ws.view import safe

    snapshot = terminals()
    address = locate(task, snapshot).get(role)
    require(address, f"Cannot locate Claude {role}. Run {task.resume_command}.")
    terminal = snapshot[address]
    pid = terminal["foreground"]["pid"]
    uid = task.data()[role]
    require(
        any(int(c["pid"]) == pid and c.get("sessionId") == uid for c in sessions.claude_registry()),
        f"Claude {role} has not registered yet.",
    )
    require(
        terminal.get("reported") and (terminal.get("status") or {}).get("state") == "idle",
        f"Wait for Claude {role} to be idle, then retry the handoff.",
    )
    capture("hc", "send", "--if", "idle", address, safe(message), cwd=task.project.root, timeout=20)


def positions():
    return {
        t["terminal"]: (s["id"], tab["id"], t["pane"])
        for s in app("ls")["spaces"]
        if not s.get("machine")
        for tab in s["tabs"]
        for t in tab["terminals"]
    }


def layouts():
    doc = core("doc.get", name="herdr-app")["value"] or {}
    return {t["id"]: t["root"] for s in doc.get("spaces", []) for t in s["tabs"]}


def shape(node):
    if node["type"] == "block":
        return node.get("content", {}).get("terminal")
    branches = node["children"]
    if len(branches) == 1:
        return shape(branches[0])
    return (node["type"], *(shape(b) for b in branches))


def equal_parts(node):
    children = node.get("children", [])
    if not children:
        return True
    part = 1 / len(children)
    return all(
        abs(c.get("size", {}).get("weight", part) - part) < 0.001 and equal_parts(c)
        for c in children
    )


def focus(address, unzoom=False):
    space, tab, pane = positions()[address]
    command("space.select", id=space)
    command("tab.select", id=tab)
    view = config() / "view.json"
    if unzoom and view.exists():
        zoomed = read(view).get("tabs", {}).get(tab, {}).get("zoomed")
        if zoomed:
            command("pane.zoom", pane=zoomed)
    command("pane.focus", pane=pane)
    require(app("status").get("focused_pane") == pane, "Herdr focus changed. Retry the task.")


def move(address, anchor, place):
    # Parking preserves the process and its terminal. Restore the pane on failure.
    require(address != anchor and address in positions(), "Terminal disappeared during repair.")
    focus(anchor)
    command("terminal.park", terminal=address)
    try:
        wait_for(
            lambda: address not in positions() and not terminals()[address].get("keep"),
            "Herdr could not detach the pane.",
        )
        focus(anchor)
        command("terminal.keep", terminal=address, place=place)
        wait_for(
            lambda: address in positions() and terminals()[address].get("keep"),
            "Herdr could not attach the pane.",
        )
    except Exception:
        if address not in positions() and address in terminals():
            command("terminal.keep", terminal=address, place="tab")
        raise


def arrange(task, targets, tabs):
    planner, worker, reviewer = (targets[role] for role in ROLES)

    def correct():
        pos, trees = positions(), layouts()
        if tabs:
            return all(shape(trees[pos[a][1]]) == a for a in targets.values())
        root = trees[pos[planner][1]]
        return shape(root) == ("row", planner, ("column", worker, reviewer)) and equal_parts(root)

    # An unrelated shell might now share a role's tab. Keep it in place.
    pos = positions()
    for address in targets.values():
        unrelated = next(
            (a for a, p in pos.items() if p[1] == pos[address][1] and a not in targets.values()),
            None,
        )
        if unrelated:
            move(address, unrelated, "tab")
    if not correct():
        pos = positions()
        if tabs:
            if pos[worker][1] == pos[planner][1]:
                move(worker, planner, "tab")
            if pos[reviewer][1] in (pos[planner][1], pos[worker][1]):
                move(reviewer, planner, "tab")
        else:
            if pos[reviewer][1] == pos[planner][1]:
                move(reviewer, planner, "tab")
            move(worker, planner, "right")
            move(reviewer, worker, "down")
        require(
            correct(),
            "Could not normalize the layout. The processes are still running. Retry this task.",
        )
    pos = positions()
    for role, address in targets.items():
        _, tab, pane = pos[address]
        title = role.title() + (f" · {task.agent(role)}" if task.mixed else "")
        command("pane.rename", pane=pane, name=title)
        if tabs or role == "planner":
            command("tab.rename", id=tab, name=f"{task.title}-{role}" if tabs else task.title)
    focus(planner, unzoom=True)


def open_roles(task, tabs=False):
    targets = locate(task)
    require(
        sessions.running(task) <= set(targets),
        "A role is starting or active outside this window. No duplicate started.",
    )
    for address in targets.values():
        if address not in positions():
            command("terminal.keep", terminal=address, place="tab")
            wait_for(lambda a=address: a in positions(), "Could not restore parked terminal.")
    pos = positions()
    spaces = {pos[a][0] for a in targets.values()}
    require(len(spaces) <= 1, "Roles are in separate spaces. Move them into one space and retry.")
    folder = str(task.project.root)
    options = [
        s["id"] for s in app("ls")["spaces"] if not s.get("machine") and s.get("folder") == folder
    ]
    space = next(iter(spaces), options[0] if options else None)
    for role in ROLES:
        if role in targets:
            continue
        argv = internal(task, "_open", role)
        anchor = "planner" if role == "worker" else "worker"
        split = False
        if role != "planner" and not tabs and anchor in targets:
            _, tab, pane = positions()[targets[anchor]]
            tree = layouts()[tab]
            expected = (
                targets["planner"]
                if role == "worker"
                else ("row", targets["planner"], targets["worker"])
            )
            split = shape(tree) == expected and equal_parts(tree)
        if split:
            result = command(
                "pane.split",
                pane=pane,
                direction="right" if role == "worker" else "down",
                argv=argv,
            )
        else:
            args = {"folder": folder, "argv": ["exec", *argv], "focus": role == "planner"}
            if space:
                result = command("tab.new", space=space, name=task.title, **args)
            else:
                result = command(
                    "space.new", name=task.project.root.name, tab=task.title, machine="", **args
                )
            space = result["space"]
        targets[role] = result["terminal"]
    wait_for(
        lambda: locate(task) == targets and len(sessions.running(task)) == 3,
        "Startup is incomplete. Check the panes for native prompts, then retry the same task.",
        timeout=90 if "cursor" in task.team else 30,
    )
    require(len(set(targets.values())) == 3, "Expected three distinct terminals.")
    arrange(task, targets, tabs)
    if "codex" in task.team and not task.project.full and not relay.active(task):
        for role in ROLES:
            if task.agent(role) == "codex":
                relay.outbox(task, role).mkdir(parents=True, mode=0o700, exist_ok=True)
        background(internal(task, "_relay", "text"), task.project.root)
        wait_for(lambda: relay.active(task), "Could not start the local message relay.")


def launch_menu(task):
    address = os.getenv("HC_TERMINAL_ID")
    pos = positions()
    require(
        address in pos and sum(t[1] == pos[address][1] for t in pos.values()) == 1,
        "Use this command from the Herdr + menu in a Git checkout.",
    )
    require(not task.path.exists(), "Task name collision. Try again.")
    sessions.prepare(task)
    command("tab.rename", id=pos[address][1], name=task.title)
    if task.team.planner == "cursor":
        return lambda: start_peers(task, address)
    start_peers(task, address)


def start_peers(task, address):
    with task.path.with_suffix(".log").open("w") as log:
        background(internal(task, "_finish", address), task.project.root, log)


def finish_menu(task, address):
    wait_for(
        lambda: locate(task).get("planner") == address and "planner" in sessions.running(task),
        "Cannot identify the menu planner.",
        timeout=90 if task.team.planner == "cursor" else 30,
    )
    open_roles(task)
