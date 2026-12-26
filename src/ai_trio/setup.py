"""Reversible user-level integrations. Preserve unrelated menu entries and skills."""

import hashlib
import json
import sys
from pathlib import Path

from .herdr import config
from .project import atomic_write, home, lock, read, require, write
from .sessions import profile

ENTRIES = {
    "ai-trio-portable-config": {
        "name": "AI Trio",
        "run": ["ai-trio-launch", "menu"],
        "tile": "#21636B",
    },
    "ai-trio-portable-cursor": {
        "name": "AI Trio · Cursor",
        "run": ["ai-trio-launch", "menu", "--cursor"],
        "icon": "icons/cursor.svg",
        "tile": "#35393D",
        "tint": True,
    },
    "ai-trio-portable": {
        "name": "AI Trio · Codex",
        "run": ["ai-trio-launch", "menu", "--codex"],
        "icon": "icons/codex.svg",
        "tile": "#146F72",
    },
    "ai-trio-portable-claude": {
        "name": "AI Trio · Claude Code",
        "run": ["ai-trio-launch", "menu", "--claude"],
        "icon": "icons/claude.svg",
        "tile": "#B35535",
    },
}


def digest(content):
    return hashlib.sha256(content.encode()).hexdigest()


ACTIONS = {
    "p": ("annotate", "planner", "Annotate Planner reply"),
    "w": ("annotate", "worker", "Annotate Worker reply"),
    "r": ("annotate", "reviewer", "Annotate Reviewer reply"),
    "d": ("review", "diff", "Review worker diff"),
    "a": ("review", "plan", "Review plan"),
    "e": ("review", "evidence", "Review evidence"),
}


def review_files(resources, desired):
    script = (resources / "review.js").read_text(encoding="utf-8")
    bindings = {}
    for key, (action, kind, title) in ACTIONS.items():
        name = "ai-trio-" + kind
        mod = config() / "mods" / name
        entry = {
            "group": "AI Trio",
            "title": title,
            "command": "mod.open",
            "args": {"name": name},
            "words": "plannotator review trio",
        }
        spec = {"place": "none", "overlay": {"width": 240, "height": 56}, "palette": [entry]}
        args = [f"AI_TRIO_HOME={home()}", sys.executable, "-I", "-m", "ai_trio", action, kind]
        desired[mod / "mod.json"] = json.dumps(spec, indent=2) + "\n"
        desired[mod / "main.js"] = script.replace("__ARGV__", json.dumps(args))
        bindings["cmd-ctrl-" + key] = "mod.open:" + name
    return bindings


def integrations(remove=False, reviews=False):
    manifest = home() / "integrations.json"
    menu = config() / "programs.json"
    skills = [Path.home() / ".agents/skills/ai-trio", profile("claude") / "skills/ai-trio"]
    resources = Path(__file__).with_name("resources")
    desired = {
        folder / name: (resources / name).read_text(encoding="utf-8")
        for folder in skills
        for name in ("SKILL.md", "protocol.md")
    }
    for role in ("worker", "reviewer"):
        name = f"ai-trio-{role}.md"
        desired[profile("cursor") / "agents" / name] = (resources / name).read_text(
            encoding="utf-8"
        )
    with lock(home() / "setup.lock"):
        prior = read(manifest) if manifest.exists() else {}
        if remove and not prior:
            print("No managed integrations found.")
            return
        require(not menu.is_symlink(), "Refusing to replace a linked programs.json.")
        bindings = {}
        had_global = False
        if reviews or prior.get("bindings"):
            bindings = review_files(resources, desired)
            keys = config() / "keys.json"
            require(
                keys.is_file() and not keys.is_symlink(), "Start Herdr first to create keys.json."
            )
            keymap = read(keys)
            had_global = prior["had_global"] if prior.get("bindings") else "global" in keymap
            global_keys = keymap.setdefault("global", {})
            require(isinstance(global_keys, dict), "Invalid Herdr global keys table.")
            for key, action in bindings.items():
                if key in global_keys:
                    require(
                        prior.get("bindings", {}).get(key) == action == global_keys[key],
                        f"Shortcut {key} already has a binding. No files changed.",
                    )
                if not remove:
                    require(
                        not any(
                            key in section for name, section in keymap.items() if name != "global"
                        ),
                        f"Shortcut {key} conflicts with another section. No files changed.",
                    )
        if prior:
            require(
                str(menu) == prior["menu"] and set(prior["files"]) <= {str(p) for p in desired},
                "Configuration paths changed. Use the original profile before updating.",
            )
        # An uninstall after an upgrade may only remove previously managed items.
        entries = ENTRIES
        if remove:
            entries = {name: entry for name, entry in ENTRIES.items() if name in prior["entries"]}
            desired = {p: body for p, body in desired.items() if str(p) in prior["files"]}
        document = read(menu) if menu.exists() else {}
        programs = document.setdefault("programs", {})
        require(isinstance(programs, dict), "Invalid Herdr programs table.")
        for name in entries:
            if name in programs:
                require(
                    name in prior.get("entries", {}) and programs[name] == prior["entries"][name],
                    f"Existing or changed menu entry {name}. No files changed.",
                )
        for path in desired:
            require(
                not path.is_symlink() and not path.parent.is_symlink(),
                f"Refusing to replace a linked file at {path}.",
            )
            if path.exists():
                require(
                    digest(path.read_text(encoding="utf-8"))
                    == prior.get("files", {}).get(str(path)),
                    f"Existing or changed integration at {path}. No files changed.",
                )
        if remove:
            for key in entries:
                programs.pop(key, None)
            if menu.exists():
                if document == {"programs": {}} and not prior["menu_existed"]:
                    menu.unlink()
                else:
                    write(menu, document)
            for path in desired:
                path.unlink(missing_ok=True)
            if bindings:
                for key in bindings:
                    global_keys.pop(key, None)
                if not global_keys and not prior.get("had_global", True):
                    keymap.pop("global", None)
                write(keys, keymap)
            for folder in {
                p.parent
                for p in desired
                if p.parent in skills or p.parent.parent == config() / "mods"
            }:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            manifest.unlink()
            print("Removed managed menu entries and skills. Histories and tasks are intact.")
            return
        if menu.exists() and not prior:
            backup = home() / "programs.before-setup.json"
            if not backup.exists():
                atomic_write(backup, menu.read_text(encoding="utf-8"))
        write(
            manifest,
            {
                "menu": str(menu),
                "menu_existed": prior.get("menu_existed", menu.exists()),
                "entries": ENTRIES,
                "bindings": bindings,
                "had_global": had_global,
                "files": {str(p): digest(t) for p, t in desired.items()},
            },
        )
        for path, content in desired.items():
            atomic_write(path, content)
        if bindings:
            global_keys.update(bindings)
            write(keys, keymap)
        programs.update(ENTRIES)
        write(menu, document)
        print(
            f"Installed AI Trio menu entries in {menu} and skills for Codex, Claude Code and Cursor."
        )
