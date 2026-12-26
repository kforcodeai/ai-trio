"""Exercise the portable workspace against real, disposable Git repositories."""

import io
import os
import shutil
import tempfile
import unittest
import uuid
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ai_trio import cli, sessions
from ai_trio.project import ROLES, Project, Task, TrioError, git
from ai_trio.ws import cli as ws
from ai_trio.ws import lifecycle, view
from ai_trio.ws.store import root


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.base),
                    "PATH": os.environ["PATH"],
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "AI_TRIO_HOME": str(self.base / "local state"),
                    "GIT_AUTHOR_NAME": "Test",
                    "GIT_COMMITTER_NAME": "Test",
                    "GIT_AUTHOR_EMAIL": "test@example.org",
                    "GIT_COMMITTER_EMAIL": "test@example.org",
                },
                clear=True,
            )
        )
        self.repo = self.init("my app")
        self.enterContext(chdir(self.repo))
        self.project = Project.discover()

    def init(self, name):
        p = self.base / name
        p.mkdir(parents=True)
        git(p, "init", "-b", "main")
        (p / "file.txt").write_text("before\n")
        (p / ".gitignore").write_text("ignored\n")
        git(p, "add", ".")
        git(p, "commit", "-m", "initial")
        return p

    def run_ws(self, *args):
        with redirect_stdout(io.StringIO()) as out:
            ws.run(list(map(str, args)))
        return out.getvalue().strip()

    def test_new_nested_reuse_and_shared_workspace(self):
        sub = self.repo / "nested"
        sub.mkdir()
        with chdir(sub):
            path = Path(self.run_ws("new", "change"))
        self.assertEqual(path, root() / "codex/worktrees/change/my app")
        self.assertEqual(git(path, "branch", "--show-current"), "")
        (path / "untouched").write_text("important")
        task = Task(self.project, "codex", "change")
        task.save({r: str(uuid.uuid4()) for r in ROLES})
        self.assertEqual(task.workspace(), path)
        with chdir(path):
            self.assertEqual(self.run_ws("new", "change"), str(path))
        with chdir(self.base):
            self.assertEqual(self.run_ws("path", "change"), str(path))
            self.assertIn("modified", self.run_ws())
            with redirect_stdout(io.StringIO()) as out:
                cli.run(["ws", "path", "change"])
            self.assertEqual(out.getvalue().strip(), str(path))
        self.assertEqual((path / "untouched").read_text(), "important")
        self.assertFalse((self.repo / "untouched").exists())

    def test_multirepo_including_duplicate_basename(self):
        other = self.init("second/my app")
        with chdir(self.base):
            args = ("new", "fix", self.repo, other, "--tool", "claude", "--branch", "fix/login")
            paths = self.run_ws(*args).splitlines()
            self.assertEqual(len(set(paths)), 2)
            self.assertEqual(paths, self.run_ws(*args).splitlines())
            for p in paths:
                self.assertEqual(git(p, "branch", "--show-current"), "fix/login")
                self.assertIn("claude/worktrees/fix", p)
            with self.assertRaises(TrioError):
                self.run_ws("path", "fix")
            self.assertIn("OK", self.run_ws("doctor"))

    def test_conflict_fails_before_creating_any_trees(self):
        other = self.init("another")
        git(other, "branch", "taken")
        with self.assertRaises(TrioError):
            self.run_ws("new", "fix", self.repo, other, "--branch", "taken")
        self.assertFalse((root() / "codex").exists())
        with self.assertRaises(TrioError):
            self.run_ws("new", "../unsafe")
        with self.assertRaises(TrioError):
            self.run_ws("new", "topic", "--branch", "../bad")

    def test_prepared_checkout_and_scratch(self):
        scratch = Path(self.run_ws("scratch", "cursor", "issue"))
        self.assertTrue(scratch.is_dir())
        p = Path(self.run_ws("prepare", "cursor", "issue"))
        self.assertFalse(p.exists())
        git(self.repo, "worktree", "add", "--detach", str(p))
        self.assertEqual(self.run_ws("path", "cursor/issue"), str(p))
        self.assertIn("OK", self.run_ws("doctor"))
        self.assertEqual(self.run_ws("new", "issue", "--tool", "cursor"), str(p))

    def test_monitor_saved_trio_and_legacy_worktree(self):
        task = Task(self.project, "codex", "old")
        task.save({r: str(uuid.uuid4()) for r in ROLES})
        with patch.object(sessions, "running", return_value={"planner", "worker"}):
            self.assertIn("no tree", self.run_ws("mon", "--once"))
            legacy = self.project.folder / "worktrees/codex/old"
            git(self.repo, "worktree", "add", "--detach", str(legacy))
            self.assertEqual(task.workspace(), legacy)
            self.assertIn("P W ·", self.run_ws("mon"))
            self.assertIn("codex/old", self.run_ws("list"))

    def test_diff_includes_committed_staged_unstaged_and_lists_untracked(self):
        p = Path(self.run_ws("new", "review"))
        (p / "file.txt").write_text("committed\n")
        git(p, "commit", "-am", "change")
        (p / "new name").write_text("staged\n")
        git(p, "add", "new name")
        (p / "new name").write_text("staged\nadditional\n")
        (p / "unknown").write_text("private contents")
        text = self.run_ws("diff", "review", "--plain")
        for part in ["+committed", "+staged", "+additional", "?? unknown"]:
            self.assertIn(part, text)
        self.assertNotIn("private contents", text)
        with (
            patch.object(view.sys.stdin, "isatty", return_value=True),
            patch.object(view.shutil, "which", return_value=None),
            patch("builtins.input", side_effect=["1", "q"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            with patch.object(out, "isatty", return_value=True):
                ws.run(["diff"])
            self.assertIn("1  ", out.getvalue())
            self.assertIn("+committed", out.getvalue())

    def test_check_from_linked_tree_only_checks_primary(self):
        p = Path(self.run_ws("new", "one"))
        (p / "untracked").touch()
        with chdir(p):
            self.assertIn("clean  main", self.run_ws("check"))
            (self.repo / "untracked").touch()
            with self.assertRaises(TrioError):
                self.run_ws("check")
        (self.repo / "untracked").unlink()
        git(self.repo, "switch", "-c", "feature")
        with self.assertRaises(TrioError):
            self.run_ws("check")
        self.assertIn("clean  feature", self.run_ws("check", "--branch", "feature"))

    def test_sync_local_remote_fast_forward_dirty_and_diverged(self):
        remote = self.repo
        clone = self.base / "clone"
        git(self.base, "clone", str(remote), str(clone))
        start = git(clone, "rev-parse", "HEAD")
        git(remote, "commit", "--allow-empty", "-m", "incoming")
        self.assertIn("Preview", self.run_ws("sync", clone))
        self.assertEqual(start, git(clone, "rev-parse", "origin/main"))
        (clone / "dirty").touch()
        with self.assertRaises(TrioError):
            self.run_ws("sync", clone, "--apply")
        self.assertEqual(start, git(clone, "rev-parse", "origin/main"))
        (clone / "dirty").unlink()
        self.run_ws("sync", clone, "--apply")
        self.assertEqual(git(remote, "rev-parse", "HEAD"), git(clone, "rev-parse", "HEAD"))
        git(clone, "commit", "--allow-empty", "-m", "local")
        git(remote, "commit", "--allow-empty", "-m", "upstream")
        prior = git(clone, "rev-parse", "HEAD")
        with self.assertRaises(TrioError):
            self.run_ws("sync", clone, "--apply")
        self.assertEqual(git(clone, "rev-parse", "HEAD"), prior)

    def test_clean_guards_and_preserves_branch(self):
        p = Path(self.run_ws("new", "old", "--branch", "feature"))
        args = ("clean", "codex/old/my app", "--apply")
        with self.assertRaises(TrioError):
            self.run_ws("clean", "old", "--apply")
        git(self.repo, "worktree", "lock", str(p))
        with self.assertRaisesRegex(TrioError, "locked"):
            self.run_ws(*args)
        git(self.repo, "worktree", "unlock", str(p))
        with (
            patch.object(lifecycle, "working_directories", return_value=[p / "sub"]),
            self.assertRaisesRegex(TrioError, "Active"),
        ):
            self.run_ws(*args)
        with (
            patch.object(sessions, "running", return_value={"reviewer"}),
            self.assertRaisesRegex(TrioError, "active trio"),
        ):
            self.run_ws(*args)
        for name in ["untracked", "ignored"]:
            (p / name).write_text("keep")
            with self.assertRaises(TrioError):
                self.run_ws(*args)
            self.assertEqual((p / name).read_text(), "keep")
            (p / name).unlink()
        self.assertIn("Preview", self.run_ws("clean", "old"))
        self.assertTrue(p.exists())
        self.run_ws(*args)
        self.assertFalse(p.exists())
        self.assertTrue(git(self.repo, "branch", "--list", "feature"))

    def test_linux_uses_visible_processes_and_warns_about_hidden_cwds(self):
        p = Path(self.run_ws("new", "busy"))
        processes = [self.base, self.repo, p]
        with (
            patch("os.readlink", side_effect=[PermissionError(), FileNotFoundError(), str(p)]),
            redirect_stderr(io.StringIO()) as warning,
        ):
            dirs = list(lifecycle.linux_working_directories(processes))
        self.assertEqual(dirs, [p])
        self.assertIn("hid some working directories", warning.getvalue())
        with (
            patch.object(lifecycle, "working_directories", return_value=dirs),
            self.assertRaisesRegex(TrioError, "Active working directory"),
        ):
            self.run_ws("clean", "codex/busy/my app", "--apply")
        self.assertTrue(p.exists())

    def test_linux_refuses_cleanup_when_no_cwds_are_visible(self):
        with (
            patch("os.readlink", side_effect=PermissionError()),
            self.assertRaisesRegex(TrioError, "Cannot check active working directories"),
        ):
            list(lifecycle.linux_working_directories([self.repo]))

    def test_detached_unreachable_commit_is_protected(self):
        p = Path(self.run_ws("new", "old"))
        git(p, "commit", "--allow-empty", "-m", "keep me")
        with self.assertRaisesRegex(TrioError, "detached commit"):
            self.run_ws("clean", "codex/old/my app", "--apply")
        self.assertTrue(p.exists())

    def test_collect_restore_link_and_cleanup(self):
        outside = self.base / ".codex/worktrees/issue" / self.repo.name
        git(self.repo, "worktree", "add", "--detach", str(outside))
        (outside / "untracked").write_text("keep")
        self.assertIn("Preview", self.run_ws("collect"))
        self.assertFalse(outside.is_symlink())
        self.run_ws("collect", "--apply")
        self.assertEqual(outside.resolve(), Path(self.run_ws("path", "issue")))
        self.assertEqual((outside / "untracked").read_text(), "keep")
        real = outside.resolve()
        outside.unlink()
        with self.assertRaises(TrioError):
            self.run_ws("doctor")
        outside.symlink_to(real)
        (outside / "untracked").unlink()
        self.run_ws("clean", "codex/issue/my app", "--apply")
        self.assertFalse(os.path.lexists(outside))

    def test_collect_does_not_claim_unknown_worktrees_or_lose_on_link_failure(self):
        outside = self.base / "handmade"
        git(self.repo, "worktree", "add", "--detach", str(outside))
        self.assertIn("Manual review", self.run_ws("collect", "--apply"))
        with self.assertRaises(TrioError):
            self.run_ws("clean", "handmade")
        with (
            patch.object(Path, "symlink_to", side_effect=OSError("blocked")),
            self.assertRaises(OSError),
        ):
            self.run_ws(
                "collect", "--from", outside, "--tool", "cursor", "--task", "trial", "--apply"
            )
        self.assertTrue((outside / ".git").is_file())
        self.assertIn(str(outside), git(self.repo, "worktree", "list", "--porcelain"))

    def test_doctor_orphans_stale_registrations_and_path_redirection(self):
        p = Path(self.run_ws("new", "stale"))
        shutil.rmtree(p)
        with self.assertRaises(TrioError):
            self.run_ws("doctor")
        with self.assertRaises(TrioError):
            self.run_ws("new", "stale")
        parent = root() / "cursor/worktrees"
        parent.mkdir(parents=True)
        (parent / "alias").symlink_to(self.repo)
        with self.assertRaises(TrioError):
            self.run_ws("new", "alias", "--tool", "cursor")
        self.assertFalse((self.repo / self.repo.name).exists())

    def test_refuses_state_below_git_checkout(self):
        state = self.repo / "local-state"
        with patch.dict(os.environ, {"AI_TRIO_HOME": str(state)}), self.assertRaises(TrioError):
            self.run_ws("new", "topic")
        self.assertFalse(state.exists())

    def test_linked_tree_replaced_since_registration(self):
        tree = Path(self.run_ws("new", "issue"))
        git(self.repo, "worktree", "move", str(tree), str(self.base / "previous"))
        git(self.repo, "worktree", "add", "--detach", str(tree))
        with self.assertRaises(TrioError):
            self.run_ws("clean", "codex/issue/my app", "--apply")
        with self.assertRaises(TrioError):
            self.run_ws("doctor")
        self.assertTrue((tree / ".git").is_file())

    def test_doctor_reports_config_damage_and_orphaned_folders(self):
        tree = Path(self.run_ws("new", "issue"))
        (tree.parent / "another").mkdir()
        with self.assertRaises(TrioError):
            self.run_ws("doctor")
        (tree.parent / "another").rmdir()
        (self.project.folder / "workspace.json").write_text("{")
        with self.assertRaises(TrioError):
            self.run_ws("doctor")
        self.assertTrue(tree.exists())

    def test_redirected_git_environment_does_not_select_other_repo(self):
        other = self.init("other")
        with patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}):
            created = Path(self.run_ws("new", "current"))
        self.assertEqual(created.name, self.repo.name)
        self.assertNotIn(str(created), git(other, "worktree", "list"))

    def test_live_monitor_rescans_and_restores_terminal(self):
        with (
            patch.object(view.time, "sleep", side_effect=[None, KeyboardInterrupt]),
            patch.object(ws, "scope", side_effect=[([], []), ([self.project], [])]) as discover,
            redirect_stdout(io.StringIO()) as out,
            patch.object(out, "isatty", return_value=True),
        ):
            ws.run(["mon"])
        self.assertEqual(discover.call_count, 2)
        self.assertIn("\033[?1049l", out.getvalue())

    def test_multi_repo_diff_and_names_with_special_characters(self):
        other = self.init("two")
        paths = self.run_ws("new", "both", self.repo, other).splitlines()
        for path in paths:
            (Path(path) / "file.txt").write_text("updated\n")
            (Path(path) / "test\tfile\nname").touch()
        text = self.run_ws("diff", "both", "--plain")
        self.assertEqual(text.count("+updated"), 2)
        self.assertIn(r"?? test\tfile\nname", text)
