"""The provider interface: every provider meets the contract, safety checks stay in the bridge core."""
import argparse
import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'code_factory'   # the moved modules; the names in ROOT only forward to them
sys.path.insert(0, str(ROOT))
import agent_bridge  # noqa: E402
import evidence  # noqa: E402
from providers import PROVIDERS  # noqa: E402
from providers.common import Outcome, Provider, RoutingError  # noqa: E402

# Every top-level name agent_bridge.py defined before providers/ (main at e5d55cc).
OLD_NAMES = ('EFFORTS', 'CODEX_EFFORTS', 'FULL_CLAUDE_ID', 'MODEL_OVERRIDES', 'PLATFORM_KEYS', 'NETWORK_KEYS',
             'AUTH_KEYS', 'RoutingError', 'resolve_cli', 'settings_files', 'effort_caps', 'strict_claude_env',
             'served_models', 'check_served', 'write_evidence', 'reviewer_environment', 'report_cli_failure',
             'persist_refreshed_credential', 'CLAUDE_OVERFLOW', 'CODEX_OVERFLOW', 'OVERFLOW_EXIT',
             'CODEX_TAIL_BYTES', 'CODEX_MATCH_BYTES', 'overflow_match', 'stream_output', 'overflow_path',
             'write_overflow', 'bridge_exit_code', 'validate_grants', 'MEMORY_SERVER', 'MEMORY_TOOLS',
             'memory_server', 'MEMORY_PREFLIGHT_SECONDS', 'SKILL_SERVER', 'SKILL_TOOLS', 'skill_server',
             'mcp_servers', 'check_memory_server', 'check_server', 'claude_memory_status', 'claude_memory_config',
             'codex_memory_config', 'read_rule', 'claude_tool_rules', 'parse_review', 'main', 'run')


class ProviderContractTests(unittest.TestCase):
    def test_old_bridge_names_are_still_reachable(self):
        self.assertEqual([n for n in OLD_NAMES if not hasattr(agent_bridge, n)], [])

    def test_registry_keeps_the_cli_choices(self):
        self.assertEqual(list(PROVIDERS), ['claude', 'codex', 'local', 'scripted'])
        self.assertEqual(agent_bridge.AUTH_KEYS, {'claude': frozenset({'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'}),
                                                  'codex': frozenset({'OPENAI_API_KEY', 'CODEX_API_KEY'}),
                                                  'local': frozenset({'FACTORY_LOCAL_API_KEY'}),
                                                  'scripted': frozenset()})

    def test_every_provider_implements_the_interface(self):
        for name, p in PROVIDERS.items():
            with self.subTest(name):
                self.assertIsInstance(p, Provider)
                self.assertEqual(p.name, name)
                if not p.is_ai:   # the scripted fixture: no login, no model checks (tests/test_scripted_provider.py)
                    self.assertFalse(p.auth_keys or p.credential_name or p.reports_served_models)
                    continue
                # A local model server needs no login file (tests/test_local_provider.py).
                for attr in ('label', 'config_env', 'config_default') + (('credential_name',) if name != 'local' else ()):
                    self.assertTrue(getattr(p, attr), attr)
                self.assertTrue(p.auth_keys)
                for method in ('execute', 'overflow', 'check_request'):
                    self.assertIsNot(getattr(type(p), method), getattr(Provider, method), method)

    def test_providers_leave_evidence_and_the_served_check_to_the_core(self):
        # The routing evidence file and the served-model check belong to the core; a provider only fills fields.
        for path in (SRC / 'providers').glob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            with self.subTest(path.name):
                self.assertNotIn('write_evidence', calls)
                self.assertNotIn('check_served', calls)


class CoreChecksTests(unittest.TestCase):
    """A provider cannot talk the core out of strict routing."""

    def args(self, d, provider='fake'):
        prompt = d / 'prompt.md'
        prompt.write_text('hi', encoding='utf-8')
        return argparse.Namespace(provider=provider, mode='builder', model='claude-opus-4-1-20250805', effort='high',
                                  prompt_file=prompt, result_file=d / 'result.json', read_dir=[], allow_command=[],
                                  memory_snapshot=None, memory_outbox=None, skill_catalog=None, skill_outbox=None)

    def run_with(self, outcome, reports=True):
        class Fake(Provider):
            name, label = 'fake', 'Fake'
            reports_served_models = reports

            def execute(self, a, prompt, env, evidence, mcp_folder):
                return outcome
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(PROVIDERS, {'fake': Fake()}):
            d = Path(tmp)
            a, record = self.args(d), {}
            try:
                code = agent_bridge.run(a, record)
            finally:
                written = (d / 'result.json').exists()
            return code, record, written

    def test_a_substituted_model_fails_even_if_the_provider_says_ok(self):
        with self.assertRaises(RoutingError):
            self.run_with(Outcome(output='done', served={'claude-sonnet-4-5-20250929': {'outputTokens': 9}}))

    def test_a_served_model_check_passes_only_for_the_requested_model(self):
        code, record, written = self.run_with(Outcome(output='done', served={'claude-opus-4-1-20250805': {}}))
        self.assertEqual((code, record['served_models_verified'], written), (0, True, True))

    def test_a_provider_without_usage_is_recorded_as_unverified(self):
        code, record, written = self.run_with(Outcome(output='done'), reports=False)
        self.assertEqual((code, record['served_models_verified'], written), (0, False, True))

    def test_a_usage_reporting_provider_that_reports_none_is_refused(self):
        with self.assertRaisesRegex(RoutingError, 'Fake reported no model usage'):
            self.run_with(Outcome(output='done'))

    def test_non_text_output_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'Fake did not return a textual final result'):
            self.run_with(Outcome(output={'not': 'text'}, served={'claude-opus-4-1-20250805': {}}))

    def test_a_failure_code_writes_no_result(self):
        code, record, written = self.run_with(Outcome(code=1))
        self.assertEqual((code, written), (1, False))


class PinningTests(unittest.TestCase):
    def test_provider_modules_are_pinned_with_the_bridge(self):
        bridge = str(ROOT / 'agent_bridge.py')
        c = {'commands': {'builder': {'argv': [sys.executable, bridge, '--provider', 'claude']}}, 'checks': []}
        pinned = evidence.toolchain_identity(c)
        for module in (SRC / 'providers').glob('*.py'):
            with self.subTest(module.name):
                self.assertEqual(pinned.get(str(module.resolve())), evidence.sha_file(module))
        self.assertIn(str((ROOT / 'agent_bridge.py').resolve()), pinned)
        # The root name only forwards: the moved bridge and the forwarder are pinned with it.
        self.assertIn(str((SRC / 'agent_bridge.py').resolve()), pinned)
        self.assertIn(str((ROOT / '_moved.py').resolve()), pinned)
        self.assertFalse([p for p in evidence.toolchain_identity({'commands': {}, 'checks': [['true']]})
                          if '/providers/' in p.replace('\\', '/')])
        self.assertIn(str((SRC / '__init__.py').resolve()), pinned)
        json.dumps(pinned)

    def test_the_mcp_servers_the_bridge_starts_are_pinned_at_their_moved_paths(self):
        bridge = str(ROOT / 'agent_bridge.py')
        argv = [sys.executable, bridge, '--provider', 'claude', '--memory-snapshot', '{snap}', '--skill-catalog', '{cat}']
        pinned = evidence.toolchain_identity({'commands': {'builder': {'argv': argv}}, 'checks': []})
        for name in ('memory_mcp.py', 'project_memory.py', 'fence.py', 'skill_mcp.py'):
            with self.subTest(name):
                self.assertIn(str((SRC / name).resolve()), pinned)
                self.assertIn(str((ROOT / name).resolve()), pinned)

    def test_a_forwarded_check_script_pins_the_code_it_runs(self):
        # Configurations name the root test_report.py; editing the moved code must still change the identity.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / 'src' / 'code_factory').mkdir(parents=True)
            (home / '_moved.py').write_text('# forwarding helper\n', encoding='utf-8')
            (home / 'test_report.py').write_text('# forwarder\n', encoding='utf-8')
            (home / 'src' / 'code_factory' / '__init__.py').write_text('', encoding='utf-8')
            moved = home / 'src' / 'code_factory' / 'test_report.py'
            moved.write_text('print(1)\n', encoding='utf-8')
            c = {'commands': {}, 'checks': [[sys.executable, str(home / 'test_report.py'), '--report', '{report}']]}
            before = evidence.toolchain_identity(c)
            self.assertIn(str(moved.resolve()), before)
            self.assertIn(str((home / '_moved.py').resolve()), before)
            moved.write_text('print(2)\n', encoding='utf-8')
            self.assertNotEqual(evidence.toolchain_identity(c), before)
            # A script with no moved counterpart pins only itself.
            (home / 'plain.py').write_text('', encoding='utf-8')
            c = {'commands': {}, 'checks': [[sys.executable, str(home / 'plain.py')]]}
            self.assertNotIn(str(moved.resolve()), evidence.toolchain_identity(c))


if __name__ == '__main__':
    unittest.main()
