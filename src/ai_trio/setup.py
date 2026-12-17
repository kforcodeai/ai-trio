"""Reversible user-level integrations. Preserve unrelated menu entries and skills."""

import hashlib
from pathlib import Path

from .herdr import config
from .project import atomic_write, home, lock, read, require, write
from .sessions import profile

ENTRIES = {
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


def integrations(remove=False):
    manifest = home() / "integrations.json"
    menu = config() / "programs.json"
    skills = [Path.home() / ".agents/skills/ai-trio", profile("claude") / "skills/ai-trio"]
    resources = Path(__file__).with_name("resources")
    desired = {
        folder / name: (resources / name).read_text(encoding="utf-8")
        for folder in skills
        for name in ("SKILL.md", "protocol.md")
    }
    with lock(home() / "setup.lock"):
        prior = read(manifest) if manifest.exists() else {}
        if remove and not prior:
            print("No managed integrations found.")
            return
        require(not menu.is_symlink(), "Refusing to replace a linked programs.json.")
        if prior:
            require(
                str(menu) == prior["menu"] and set(prior["files"]) == {str(p) for p in desired},
                "Configuration paths changed. Use the original profile before updating.",
            )
        document = read(menu) if menu.exists() else {}
        programs = document.setdefault("programs", {})
        require(isinstance(programs, dict), "Invalid Herdr programs table.")
        for name in ENTRIES:
            if name in programs:
                require(
                    name in prior.get("entries", {}) and programs[name] == prior["entries"][name],
                    f"Existing or changed menu entry {name}. No files changed.",
                )
        for path in desired:
            require(
                not path.is_symlink() and not path.parent.is_symlink(),
                f"Refusing to replace a linked skill at {path}.",
            )
            if path.exists():
                require(
                    digest(path.read_text(encoding="utf-8"))
                    == prior.get("files", {}).get(str(path)),
                    f"Existing or changed skill at {path}. No files changed.",
                )
        if remove:
            for key in ENTRIES:
                programs.pop(key, None)
            if menu.exists():
                if document == {"programs": {}} and not prior["menu_existed"]:
                    menu.unlink()
                else:
                    write(menu, document)
            for path in desired:
                path.unlink(missing_ok=True)
            for folder in skills:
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
                "files": {str(p): digest(t) for p, t in desired.items()},
            },
        )
        for path, content in desired.items():
            atomic_write(path, content)
        programs.update(ENTRIES)
        write(menu, document)
        print(f"Installed AI Trio menu entries in {menu} and skills for Codex and Claude Code.")
