"""Exercise PATH selection with a disposable home and an offline stand-in for uv."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_trio.config import EXAMPLE

INSTALL = Path(__file__).resolve().parents[1] / "scripts/install-alongside"


def executable(path, body):
    path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
    path.chmod(0o755)


class AlongsideTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "test home"
        self.old = home / "bin"
        self.old.mkdir(parents=True)
        self.base = home / ".local/share/ai-trio/alongside"
        self.bin = self.base / "bin"
        self.env = {
            "HOME": str(home),
            "PATH": os.pathsep.join([str(self.old), os.environ["PATH"]]),
            "PYTHON_FOR_TEST": sys.executable,
        }
        executable(self.old / "ai-trio", 'touch "$HOME/started"\necho previous')
        executable(self.old / "aiws", "echo original")
        executable(
            self.old / "uv",
            """if [ "$1" = venv ]; then
    for dir do :; done
    mkdir -p "$dir/bin"
    ln -s "$PYTHON_FOR_TEST" "$dir/bin/python"
else
    [ "$1" = pip ] && [ "$2" = install ] && [ "$3" = --python ] || exit 1
    for cmd in ai-trio ai-trio-launch; do
        target="$(dirname "$4")/$cmd"
        printf '%s\\n' '#!/bin/sh' 'exec "$PYTHON_FOR_TEST" -I -m ai_trio "$@"' > "$target"
        chmod +x "$target"
    done
fi""",
        )
        self.repo = home / "repo"
        self.execute("git", "init", "-q", str(self.repo), cwd=home)

    def execute(self, *args, cwd=None, check=True):
        return subprocess.run(
            args, env=self.env, cwd=cwd or self.repo, capture_output=True, text=True, check=check
        )

    def test_init_and_reinstall_preserve_previous_tools(self):
        self.execute(INSTALL)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        self.execute(INSTALL)
        self.assertIn("Quick start", self.execute("ai-trio", "--help").stdout)
        self.execute("ai-trio", "init")
        self.assertEqual((self.repo / ".ai-trio.toml").read_text(), EXAMPLE)
        self.assertIn("planner", self.execute("ai-trio-launch", "config").stdout)
        self.assertFalse((self.old.parent / "started").exists())
        self.assertEqual(self.execute("aiws").stdout.strip(), "original")
        self.assertEqual(self.execute("ai-trio-legacy").stdout.strip(), "previous")
        self.assertTrue((self.bin / "ai-trio-legacy").samefile(self.old / "ai-trio"))

    def test_unmanaged_directory_and_modified_commands_are_preserved(self):
        self.bin.mkdir(parents=True)
        custom = self.bin / "ai-trio"
        custom.write_text("keep")
        result = self.execute(INSTALL, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unmanaged", result.stderr)
        (self.base / ".managed").touch()
        result = self.execute(INSTALL, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(custom.read_text(), "keep")
        self.assertFalse((self.base / "venv").exists())
