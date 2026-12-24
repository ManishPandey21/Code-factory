"""Names reached through the factory module object must exist on it.

repair.repair_candidate receives the factory module as `f` and calls `f.<name>`. Linters
cannot see those uses, so an import that looks unused in factory.py may be load-bearing.
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import factory  # noqa: E402


class FactoryModuleSurfaceTests(unittest.TestCase):
    def test_every_name_repair_reaches_through_factory_exists(self):
        used = set(re.findall(r'\bf\.([A-Za-z_]\w*)', (ROOT / 'repair.py').read_text(encoding='utf-8')))
        self.assertTrue(used, 'repair.py no longer reaches factory through `f`; update this test')
        missing = sorted(n for n in used if not hasattr(factory, n))
        self.assertEqual(missing, [], 'factory.py must import (and mark # noqa: F401) these names')


class RuntimeSurfaceTests(unittest.TestCase):
    """runtime.py was split into core/ and workspace/; every name it defined is still reachable as runtime.<name>."""

    # Every top-level name runtime.py defined before the split (main at 9580e6f).
    NAMES = ('CLI_SLOTS', 'VERIFY_LOCK', 'GIT_LOCK', 'ACTIVE', 'STOP', 'FactoryError', 'TransientError', 'git',
             'locations', 'worktree_root', 'default_config', 'config_hash', 'alive', 'lock', '_positive_int',
             'validate_context', 'validate_strict_command', 'config', 'CONFIG_PATH', 'committed_config',
             'CONFIG_GATE', 'BASE_GATE', 'SETUP_GATES', 'UNRECORDED_MERGE', 'require_clean_base',
             'require_committed_config', 'COMPLEXITIES', 'MAX_ATTEMPTS', 'attempt_limit', 'reserved', 'protected',
             'within', 'overlap', 'changed_entries', 'diff_paths', 'assert_committed_scope', 'dirty', 'scoped',
             'command', 'kill_tree', 'interrupt', 'invoke', 'PromptTooLong', 'overflow_marker',
             '_valid_overflow_marker', 'run_agent')

    def test_every_former_name_is_re_exported_as_the_same_object(self):
        import importlib
        import runtime
        modules = [importlib.import_module(m) for m in ('core.errors', 'core.config', 'workspace.git',
                                                        'workspace.paths', 'workspace.locks', 'workspace.scope',
                                                        'workspace.process')]
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertTrue(hasattr(runtime, name))
                owner = next(m for m in modules if name in vars(m))
                self.assertIs(getattr(runtime, name), getattr(owner, name))

    def test_shared_state_is_one_object(self):
        import runtime
        from workspace import locks, process
        self.assertIs(runtime.STOP, process.STOP)
        self.assertIs(runtime.ACTIVE, process.ACTIVE)
        self.assertIs(runtime.GIT_LOCK, locks.GIT_LOCK)


class FactorySplitSurfaceTests(unittest.TestCase):
    """Subcommand bodies moved to cli/; factory.<name> still reaches each one."""

    MOVED = {'cli.publication': ('publish', 'policy_approve'),
             'cli.reconcile': ('ANCESTRY_LOST', 'RESTORABLE', 'merged_from', 'reconcile_ancestry'),
             'cli.refresh': ('REFRESH_REFUSALS', 'refresh', 'clean_base'),
             'cli.commands': ('memory_command', 'coordinator_command', 'goal_command', 'proposal_command',
                              'plan_command', 'context_show', 'context_command')}

    def test_moved_names_are_re_exported(self):
        import importlib
        for module, names in self.MOVED.items():
            owner = importlib.import_module(module)
            for name in names:
                with self.subTest(name=name):
                    self.assertIs(getattr(factory, name), getattr(owner, name))


if __name__ == '__main__':
    unittest.main()
