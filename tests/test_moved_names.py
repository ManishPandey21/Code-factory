"""The factory's code lives in src/code_factory/; every former top-level name still works.

Users' configs hold absolute paths to agent_bridge.py and test_report.py, the docs say
`python factory.py ...`, and tests and tools import `records`, `api.tickets` and so on. Each of
those names is now a forwarder in the checkout root (see _moved.py and ADR 009).
"""
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'code_factory'
sys.path.insert(0, str(ROOT))

PACKAGES = ('api', 'cli', 'core', 'providers', 'workspace')


def moved_modules():
    return sorted(p.stem for p in SRC.glob('*.py') if p.name != '__init__.py')


class MovedNames(unittest.TestCase):
    def test_every_module_and_package_moved_has_a_forwarder(self):
        self.assertGreater(len(moved_modules()), 40)
        for name in moved_modules():
            with self.subTest(name):
                self.assertTrue((ROOT / f'{name}.py').is_file())
        for pkg in PACKAGES:
            with self.subTest(pkg):
                self.assertTrue((ROOT / pkg / '__init__.py').is_file())
        # Nothing but forwarders and the forwarding helper is left in the root.
        left = {p.stem for p in ROOT.glob('*.py')} - set(moved_modules()) - {'_moved'}
        self.assertEqual(left, set())

    def test_forwarders_hold_no_code(self):
        for path in [*ROOT.glob('*.py'), *(ROOT / pkg / '__init__.py' for pkg in PACKAGES)]:
            if path.name == '_moved.py':
                continue
            with self.subTest(path.name):
                lines = [ln for ln in path.read_text(encoding='utf-8').splitlines() if ln.strip()]
                self.assertEqual(len(lines), 3, 'a forwarder is a docstring, the import and the forward call')
                self.assertEqual(lines[1], 'from _moved import forward')

    def test_old_import_names_are_the_same_module_objects(self):
        for name in moved_modules():
            with self.subTest(name):
                self.assertIs(importlib.import_module(name), importlib.import_module(f'code_factory.{name}'))
        for pkg in PACKAGES:
            self.assertIs(importlib.import_module(pkg), importlib.import_module(f'code_factory.{pkg}'))
            for sub in sorted(p.stem for p in (SRC / pkg).glob('*.py') if p.name != '__init__.py'):
                with self.subTest(f'{pkg}.{sub}'):
                    self.assertIs(importlib.import_module(f'{pkg}.{sub}'),
                                  importlib.import_module(f'code_factory.{pkg}.{sub}'))

    def test_a_patch_on_the_old_name_reaches_the_moved_code(self):
        from unittest import mock
        import records
        from code_factory import records as moved
        with mock.patch.object(records, 'is_ticket_subject', return_value='patched'):
            self.assertEqual(moved.is_ticket_subject('x'), 'patched')

    def test_moved_code_imports_only_package_names(self):
        # A bare `import records` inside the package would load a second copy through the forwarder's
        # import path only when the root is on sys.path; the package must not depend on that.
        bare = set(moved_modules()) | set(PACKAGES)
        for path in SRC.rglob('*.py'):
            for line in path.read_text(encoding='utf-8').splitlines():
                words = line.split()
                if len(words) >= 2 and words[0] in ('import', 'from') and words[1].split('.')[0] in bare:
                    self.fail(f'{path.relative_to(ROOT)}: {line.strip()}')

    def test_the_package_imports_without_the_checkout_root_on_the_path(self):
        code = ('import sys; sys.path.remove(sys.argv[1]) if sys.argv[1] in sys.path else None; '
                'import code_factory.factory, code_factory.agent_bridge, code_factory.ledger_view; '
                'print("records" in sys.modules)')
        p = subprocess.run([sys.executable, '-c', code, str(ROOT)], cwd=str(SRC.parent), capture_output=True,
                           text=True, encoding='utf-8')
        self.assertEqual((p.returncode, p.stdout.strip()), (0, 'False'), p.stderr)

    def test_documented_commands_run_through_their_old_paths(self):
        for script in ('factory.py', 'agent_bridge.py', 'configure.py', 'test_report.py', 'memory_mcp.py', 'skill_mcp.py',
                       'coordinator_mcp.py'):
            with self.subTest(script):
                p = subprocess.run([sys.executable, str(ROOT / script), '--help'], capture_output=True, text=True,
                                   encoding='utf-8', cwd=tempfile.gettempdir())
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn('usage:', p.stdout)

    def test_paths_the_factory_hands_out_point_at_real_files(self):
        from code_factory import HOME, agent_skills, autopilot, providers
        from code_factory.providers import common
        self.assertEqual(HOME, ROOT)
        self.assertTrue(autopilot.FACTORY.is_file())
        self.assertTrue(agent_skills.SKILLS_ROOT.is_dir())
        self.assertTrue((HOME / 'web' / 'index.html').is_file())
        self.assertTrue(providers.PROVIDERS)
        for script in (common.BRIDGE_DIR / 'memory_mcp.py', common.BRIDGE_DIR / 'skill_mcp.py'):
            self.assertTrue(script.is_file(), script)

    def test_coordinator_config_starts_a_server_that_exists(self):
        # Before the move, cli/commands.py looked for coordinator_mcp.py beside itself, in cli/.
        from code_factory.cli import commands
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            from unittest import mock
            with mock.patch('code_factory.coordinator.validate_settings'), \
                    mock.patch('code_factory.coordinator.worker_spec'), \
                    mock.patch('code_factory.coordinator.coordinator_segment', return_value=''), \
                    mock.patch('sys.stdout'):
                commands.coordinator_command(Path(tmp), home, {})
            server = json.loads((home / 'coordinator' / 'mcp.json').read_text(encoding='utf-8'))
            script = Path(server['mcpServers']['factory_coordinator']['args'][0])
            self.assertTrue(script.is_file(), script)


if __name__ == '__main__':
    unittest.main()
