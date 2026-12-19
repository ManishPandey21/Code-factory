import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cold_workspace  # noqa: E402
from cold_workspace import ColdWorkspaceError, clone_candidate, env_for_checks, remove_checkout


class ColdWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.git(self.source, "init", "-q", "-b", "main")
        self.git(self.source, "config", "user.name", "Fixture")
        self.git(self.source, "config", "user.email", "fixture@example.invalid")
        (self.source / ".gitignore").write_text("private.flag\n", encoding='utf-8')
        (self.source / "module.py").write_text("value = 1\n", encoding='utf-8')
        self.git(self.source, "add", ".")
        self.git(self.source, "commit", "-qm", "base")
        self.base = self.git(self.source, "rev-parse", "HEAD")
        (self.source / "module.py").write_text("value = 2\n", encoding='utf-8')
        self.git(self.source, "commit", "-qam", "candidate")
        self.head = self.git(self.source, "rev-parse", "HEAD")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, directory, *args):
        return subprocess.check_output(["git", "-C", str(directory), *args],
                                       text=True, stderr=subprocess.PIPE, encoding='utf-8').strip()

    def test_checkout_is_exact_independent_and_has_no_builder_artifacts(self):
        (self.source / "private.flag").write_text("builder state", encoding='utf-8')
        (self.source / "transcript.txt").write_text("untracked transcript", encoding='utf-8')
        (self.source / "module.py").write_text("uncommitted builder change", encoding='utf-8')
        destination = clone_candidate(self.source, self.root / "verifier", self.head, self.base)
        self.assertTrue((destination / ".git").is_dir())
        self.assertEqual(self.git(destination, "rev-parse", "HEAD"), self.head)
        self.assertEqual(self.git(destination, "rev-parse", "--git-common-dir"), ".git")
        self.assertEqual(self.git(destination, "status", "--porcelain"), "")
        self.assertEqual(self.git(destination, "remote"), "")
        self.assertFalse((destination / "private.flag").exists())
        self.assertFalse((destination / "transcript.txt").exists())
        self.assertEqual((destination / "module.py").read_text(encoding='utf-8'), "value = 2\n")
        self.assertFalse((destination / ".git/objects/info/alternates").exists())
        source_inodes = {(p.stat().st_dev, p.stat().st_ino)
                         for p in (self.source / ".git/objects").rglob("*") if p.is_file()}
        for p in (destination / ".git/objects").rglob("*"):
            if p.is_file():
                self.assertNotIn((p.stat().st_dev, p.stat().st_ino), source_inodes)

    def test_source_hooks_and_configuration_are_not_copied_or_executed(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        sentinel = self.root / "hook-ran"
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\ntouch '" + str(sentinel) + "'\n", encoding='utf-8')
        hook.chmod(0o755)
        self.git(self.source, "config", "core.hooksPath", str(hooks))
        self.git(self.source, "config", "factory.private", "private-value")
        destination = clone_candidate(self.source, self.root / "verifier", self.head, self.base)
        self.assertFalse(sentinel.exists())
        config = self.git(destination, "config", "--local", "--list")
        self.assertNotIn("private-value", config)
        self.assertNotIn(str(hooks), config)
        self.assertFalse((destination / ".git/hooks/post-checkout").exists())

    def test_reject_existing_destination_without_removing_work(self):
        destination = self.root / "existing"
        destination.mkdir()
        keep = destination / "keep"
        keep.write_text("user work", encoding='utf-8')
        with self.assertRaises(ColdWorkspaceError):
            clone_candidate(self.source, destination, self.head, self.base)
        self.assertEqual(keep.read_text(encoding='utf-8'), "user work")

    def test_reject_non_ancestor_base(self):
        self.git(self.source, "checkout", "--orphan", "unrelated")
        self.git(self.source, "commit", "-qm", "unrelated")
        unrelated = self.git(self.source, "rev-parse", "HEAD")
        with self.assertRaises(ColdWorkspaceError):
            clone_candidate(self.source, self.root / "verifier", self.head, unrelated)

    def test_reject_unpinned_refs(self):
        with self.assertRaises(ColdWorkspaceError):
            clone_candidate(self.source, self.root / "verifier", "HEAD", self.base)

    def test_timeout_fails_closed(self):
        with patch("cold_workspace.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 120)):
            with self.assertRaises(ColdWorkspaceError):
                clone_candidate(self.source, self.root / "verifier", self.head, self.base)

    def test_environments_are_fresh_private_and_omit_secrets(self):
        with patch.dict(os.environ, {"API_KEY": "secret", "GH_TOKEN": "secret",
                                   "GIT_DIR": "bad", "PYTHONPATH": "bad",
                                   "CLAUDE_CODE_SESSION_ID": "builder-session"}):
            first = env_for_checks(self.root / "verifier", "ticket/first")
            second = env_for_checks(self.root / "verifier", "ticket/first")
        for key in ("API_KEY", "GH_TOKEN", "GIT_DIR", "PYTHONPATH", "CLAUDE_CODE_SESSION_ID"):
            self.assertNotIn(key, first)
        self.assertNotEqual(first["HOME"], second["HOME"])
        self.assertEqual(first["FACTORY_NAMESPACE"], "ticket/first")
        self.assertEqual(Path(first["HOME"]).parent, self.root)
        self.assertTrue(Path(first["TMPDIR"]).is_dir())
        if os.name == "posix":
            self.assertEqual(Path(first["HOME"]).stat().st_mode & 0o777, 0o700)

    def test_ambient_git_config_cannot_redirect_checkout(self):
        bad_config = self.root / "bad-global"
        bad_config.write_text("[init]\n templateDir = /nonexistent\n", encoding='utf-8')
        with patch.dict(os.environ, {"GIT_DIR": "/bad", "GIT_WORK_TREE": "/bad",
                                   "GIT_CONFIG_GLOBAL": str(bad_config)}):
            destination = clone_candidate(self.source, self.root / "verifier", self.head, self.base)
        self.assertEqual(self.git(destination, "rev-parse", "HEAD"), self.head)


class RemoveCheckoutTests(unittest.TestCase):
    """remove_checkout's error handler, driven by removals that fail once (the tests may run as root)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.clone = self.root / "planner-clone"
        (self.clone / "sub").mkdir(parents=True)
        (self.clone / "sub" / "file.txt").write_text("x", encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def fail_once(real, name):
        failed = []

        def flaky(path, *args, **kwargs):
            if not isinstance(path, int) and os.path.basename(os.fspath(path)) == name and not failed:
                failed.append(path)
                raise PermissionError(13, "Permission denied", os.fspath(path))
            return real(path, *args, **kwargs)
        return flaky

    def test_handler_never_changes_a_symlink_target_or_the_parent_of_the_checkout(self):
        # Read-only, so a chmod through the link shows on Windows too, where chmod only sets the
        # read-only flag. Modes are compared with what the platform reported before the removal.
        outside = self.root / "outside-secret"
        outside.write_text("secret", encoding='utf-8')
        outside.chmod(0o444)
        self.root.chmod(0o755)
        outside_mode, root_mode = outside.stat().st_mode, self.root.stat().st_mode
        os.symlink(outside, self.clone / "sub" / "link")
        try:
            with patch.object(os, "unlink", self.fail_once(os.unlink, "link")), \
                    patch.object(os, "rmdir", self.fail_once(os.rmdir, "planner-clone")):
                remove_checkout(self.clone)
            self.assertFalse(self.clone.exists())
            self.assertEqual(outside.stat().st_mode, outside_mode)
            self.assertEqual(self.root.stat().st_mode, root_mode)
        finally:
            outside.chmod(0o644)  # so the temporary directory can be removed on Windows

    def test_unreadable_directory_is_removed_without_a_type_error(self):
        with patch.object(os, "open", self.fail_once(os.open, "sub")), \
                patch.object(os, "scandir", self.fail_once(os.scandir, "sub")):
            remove_checkout(self.clone)
        self.assertFalse(self.clone.exists())

    def test_a_removal_that_keeps_failing_raises_an_os_error(self):
        def refuse(path, *args, **kwargs):
            raise PermissionError(13, "Permission denied", os.fspath(path))
        with patch.object(os, "unlink", refuse):
            with self.assertRaises(OSError):
                remove_checkout(self.clone)


if __name__ == "__main__":
    unittest.main()
