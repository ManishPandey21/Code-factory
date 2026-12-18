"""Candidate checkouts must not live under a .git directory, where agent CLIs refuse to edit."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import worktree_root  # noqa: E402
import test_factory as fixtures  # noqa: E402


class WorktreeRootTests(unittest.TestCase):
    def test_home_inside_dot_git_puts_checkouts_beside_the_repository(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('INFRA_FACTORY_WORKTREES', None)
            home = Path('/work/shop/.git/infra-factory')
            self.assertEqual(worktree_root(home), Path('/work/shop.factory-worktrees'))

    def test_home_outside_dot_git_keeps_checkouts_in_the_home(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('INFRA_FACTORY_WORKTREES', None)
            home = Path('/work/shop-gitdir/infra-factory')
            self.assertEqual(worktree_root(home), home / 'worktrees')

    def test_environment_override_wins(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {'INFRA_FACTORY_WORKTREES': tmp}):
            self.assertEqual(worktree_root(Path('/work/shop/.git/infra-factory')), Path(tmp).resolve())


class DispatchedWorktreeTests(unittest.TestCase):
    setUp = fixtures.FactoryTests.setUp
    tearDown = fixtures.FactoryTests.tearDown
    git = fixtures.FactoryTests.git
    commit = fixtures.FactoryTests.commit
    cli = fixtures.FactoryTests.cli
    add = fixtures.FactoryTests.add
    states = fixtures.FactoryTests.states

    def test_builder_worktree_is_outside_any_dot_git_directory(self):
        self.add('A'); self.cli('run', '--execute')
        row = self.states()['A']
        self.assertEqual(row['state'], 'READY', row['error'])
        work = Path(row['worktree'])
        self.assertNotIn('.git', work.parts)
        self.assertEqual(work.parent, self.repo.resolve().parent / (self.repo.name + '.factory-worktrees'))


if __name__ == '__main__':
    unittest.main()
