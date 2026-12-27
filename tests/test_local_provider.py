"""--provider local: the Codex CLI pointed at a local model server (Ollama, vLLM, llama.cpp)."""
import argparse
import contextlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import configure  # noqa: E402
from core.config import validate_strict_command  # noqa: E402
from providers import PROVIDERS  # noqa: E402
from providers.local import (DEFAULT_BASE_URL, check_base_url, is_loopback,  # noqa: E402
                             local_provider_config)

# A fake `codex` that records how it was started and answers like `codex exec`.
FAKE_CODEX = '''import json, os, sys
from pathlib import Path
prompt = sys.stdin.read()
Path(WITNESS).write_text(json.dumps({'argv': sys.argv[1:], 'env': {k: os.environ.get(k) for k in
    ('OPENAI_API_KEY', 'CODEX_API_KEY', 'FACTORY_LOCAL_API_KEY', 'CODEX_HOME')}, 'prompt': prompt}))
answer = REVIEW if '--sandbox' in sys.argv and sys.argv[sys.argv.index('--sandbox') + 1] == 'read-only' else 'built it'
Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text(answer)
'''
REVIEW = json.dumps({'verdict': 'PASS', 'reviewed_head': 'abc', 'base': 'def', 'findings': []})


@contextlib.contextmanager
def model_server(models=('qwen3-coder:30b',), status=200):
    """A stand-in for a local server's /v1/models; records the Authorization header it saw."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({'path': self.path, 'auth': self.headers.get('Authorization')})
            body = json.dumps({'object': 'list', 'data': [{'id': m, 'object': 'model'} for m in models]}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}/v1', seen
    finally:
        server.shutdown()
        server.server_close()


@unittest.skipUnless(os.name == 'posix', 'Executable fixture uses POSIX shebang')
class LocalBridgeTests(unittest.TestCase):
    def bridge(self, d, *flags, mode='builder', model='qwen3-coder:30b', provider='local', env_extra=None):
        witness = d / 'witness.json'
        fake = d / 'codex'
        fake.write_text('#!' + sys.executable + '\n' + FAKE_CODEX.replace('WITNESS', repr(str(witness)))
                        .replace('REVIEW', repr(REVIEW)), encoding='utf-8')
        fake.chmod(0o755)
        (d / 'prompt.txt').write_text('Do the ticket', encoding='utf-8')
        env = dict(os.environ, PATH=str(d) + os.pathsep + os.environ.get('PATH', ''),
                   OPENAI_API_KEY='must-not-reach-a-local-reviewer')
        env.pop('FACTORY_LOCAL_API_KEY', None)
        env.update(env_extra or {})
        p = subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', provider, '--mode', mode,
                            '--model', model, *flags, '--prompt-file', str(d / 'prompt.txt'),
                            '--result-file', str(d / 'result.json')],
                           env=env, capture_output=True, text=True, encoding='utf-8')
        ran = json.loads(witness.read_text(encoding='utf-8')) if witness.exists() else None
        return p, ran

    def evidence(self, d):
        return json.loads((d / 'result.routing.json').read_text(encoding='utf-8'))

    def test_strict_builder_points_codex_at_the_local_server(self):
        with tempfile.TemporaryDirectory() as td, model_server() as (url, seen):
            d = Path(td)
            p, ran = self.bridge(d, '--base-url', url + '/', '--effort', 'medium', '--strict-routing')
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            argv = ran['argv']
            self.assertEqual(argv[0], 'exec')
            for item in ('model_provider="factory_local"', f'model_providers.factory_local.base_url="{url}"',
                         'model_providers.factory_local.wire_api="responses"', 'model_reasoning_effort="medium"'):
                self.assertIn(item, argv)
            self.assertFalse(any('env_key' in x for x in argv), 'no API key was given')
            self.assertEqual(argv[argv.index('--model') + 1], 'qwen3-coder:30b')
            self.assertEqual(argv[argv.index('--sandbox') + 1], 'workspace-write')
            self.assertEqual(json.loads((d / 'result.json').read_text(encoding='utf-8')), {'summary': 'built it'})
            ev = self.evidence(d)
            self.assertEqual((ev['provider'], ev['outcome'], ev['requested_model'], ev['base_url']),
                             ('local', 'ok', 'qwen3-coder:30b', url))
            self.assertEqual(ev['local_endpoint'], {'base_url': url, 'loopback': True, 'api_key_used': False,
                                                    'model_listed': True})
            self.assertIs(ev['served_models_verified'], False)
            self.assertEqual(seen, [{'path': '/v1/models', 'auth': None}])

    def test_strict_run_refuses_a_model_the_server_does_not_serve(self):
        with tempfile.TemporaryDirectory() as td, model_server(models=('llama3.2:3b',)) as (url, _):
            d = Path(td)
            p, ran = self.bridge(d, '--base-url', url, '--effort', 'high', '--strict-routing')
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("does not serve model 'qwen3-coder:30b'", p.stderr)
            self.assertIsNone(ran, 'the CLI must not start')
            ev = self.evidence(d)
            self.assertEqual(ev['outcome'], 'routing_refused')
            self.assertIs(ev['local_endpoint']['model_listed'], False)

    def test_strict_run_refuses_when_the_server_is_down(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with model_server() as (url, _):
                pass   # closed again: nothing listens on that port now
            p, ran = self.bridge(d, '--base-url', url, '--effort', 'low', '--strict-routing')
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn('did not answer /models', p.stderr)
            self.assertIsNone(ran)
            self.assertEqual(self.evidence(d)['outcome'], 'routing_refused')

    def test_strict_run_refuses_a_claude_only_effort(self):
        with tempfile.TemporaryDirectory() as td, model_server() as (url, seen):
            d = Path(td)
            p, ran = self.bridge(d, '--base-url', url, '--effort', 'max', '--strict-routing')
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn('not supported for local', p.stderr)
            self.assertEqual((ran, seen), (None, []))

    def test_reviewer_gets_a_bare_profile_and_only_the_local_key(self):
        with tempfile.TemporaryDirectory() as td, model_server() as (url, seen):
            d = Path(td)
            p, ran = self.bridge(d, '--base-url', url, '--effort', 'medium', '--strict-routing', mode='reviewer',
                                 env_extra={'FACTORY_LOCAL_API_KEY': 'fixture-local-key'})
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual(json.loads((d / 'result.json').read_text(encoding='utf-8'))['verdict'], 'PASS')
            env = ran['env']
            self.assertIsNone(env['OPENAI_API_KEY'])
            self.assertEqual(env['FACTORY_LOCAL_API_KEY'], 'fixture-local-key')
            self.assertFalse(Path(env['CODEX_HOME']).exists(), 'the disposable profile is removed')
            self.assertIn('model_providers.factory_local.env_key="FACTORY_LOCAL_API_KEY"', ran['argv'])
            self.assertEqual(ran['argv'][ran['argv'].index('--sandbox') + 1], 'read-only')
            self.assertEqual(seen[0]['auth'], 'Bearer fixture-local-key')
            self.assertIs(self.evidence(d)['local_endpoint']['api_key_used'], True)
            self.assertNotIn('fixture-local-key', (d / 'result.routing.json').read_text(encoding='utf-8'))

    def test_default_endpoint_is_ollama_and_legacy_runs_skip_the_model_check(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            p, ran = self.bridge(d)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn(f'model_providers.factory_local.base_url="{DEFAULT_BASE_URL}"', ran['argv'])

    def test_base_url_is_refused_for_other_providers_and_checked_for_local(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            p, ran = self.bridge(d, '--base-url', 'http://localhost:8000/v1', provider='codex', model='gpt-5')
            self.assertEqual(p.returncode, 2)
            self.assertIn('--base-url is for --provider local only', p.stderr)
            for bad in ('ftp://localhost/v1', 'http://user:pw@localhost:8000/v1', 'http://localhost/v1?x=1',
                        'localhost:11434'):
                with self.subTest(bad):
                    p, ran = self.bridge(d, '--base-url', bad)
                    self.assertEqual(p.returncode, 2, p.stderr)
                    self.assertIsNone(ran)


class LocalUnitTests(unittest.TestCase):
    def test_registered_after_codex_with_no_login_file(self):
        self.assertEqual(list(PROVIDERS), ['claude', 'codex', 'local', 'scripted'])
        local = PROVIDERS['local']
        self.assertTrue(local.is_ai)
        self.assertIsNone(local.credential_name)
        self.assertEqual(local.auth_keys, frozenset({'FACTORY_LOCAL_API_KEY'}))

    def test_base_url_rules(self):
        self.assertEqual(check_base_url('http://localhost:8080/v1/'), 'http://localhost:8080/v1')
        self.assertEqual(check_base_url('https://gpu-box.lan:8000/v1'), 'https://gpu-box.lan:8000/v1')
        for bad in ('', 'localhost:11434', 'http:///v1', 'http://a b/v1', 'http://h/v1#x', 'http://h/"v1'):
            with self.subTest(bad), self.assertRaises(ValueError):
                check_base_url(bad)
        self.assertTrue(is_loopback('http://127.0.0.1:8000/v1'))
        self.assertTrue(is_loopback('http://[::1]:8000/v1'))
        self.assertFalse(is_loopback('http://10.0.0.5:8000/v1'))

    def test_config_is_valid_toml_values(self):
        args = local_provider_config('http://localhost:8000/v1', {})
        self.assertEqual(args[1], 'model_provider="factory_local"')
        self.assertEqual(len(args), 8)

    def test_overflow_messages_of_each_server(self):
        local = PROVIDERS['local']
        for text in ("This model's maximum context length is 32768 tokens.",                 # vLLM
                     'the request exceeds the available context size, try increasing it',    # llama.cpp
                     'error: context_length_exceeded'):                                       # Codex
            with self.subTest(text):
                self.assertTrue(local.overflow(text))
        self.assertIsNone(local.overflow('all good'))


class LocalConfigureTests(unittest.TestCase):
    def test_route_takes_a_model_id_with_a_colon(self):
        self.assertEqual(configure.parse_route('builder_routine=local:qwen3-coder:30b:medium'),
                         ('builder_routine', ('local', 'qwen3-coder:30b', 'medium')))
        self.assertEqual(configure.parse_route('reviewer_spec=codex:gpt-6.1-sol:high'),
                         ('reviewer_spec', ('codex', 'gpt-6.1-sol', 'high')))
        for bad in ('builder_routine=codex:a:b:medium', 'builder_routine=local:qwen3:max',
                    'builder_routine=ollama:qwen3:low', 'builder_routine=local:medium'):
            with self.subTest(bad), self.assertRaises(argparse.ArgumentTypeError):
                configure.parse_route(bad)

    def test_local_command_pins_the_endpoint_and_passes_config_checks(self):
        bridge = ROOT / 'agent_bridge.py'
        skill = ROOT / 'skills' / 'factory-builder-backend' / 'SKILL.md'
        for role in ('builder_routine', 'reviewer_spec', 'compactor'):
            with self.subTest(role):
                spec = configure.mapping(bridge, skill, role, 'local', 'qwen3-coder:30b', 'medium',
                                         base_url='http://localhost:8000/v1')
                argv = spec['argv']
                self.assertEqual(argv[2:6], ['--provider', 'local', '--base-url', 'http://localhost:8000/v1'])
                self.assertEqual((spec['provider'], spec['model']), ('local', 'qwen3-coder:30b'))
                validate_strict_command(role, spec)
        default = configure.mapping(bridge, skill, 'reviewer_spec', 'local', 'm', 'low')
        self.assertEqual(default['argv'][4:6], ['--base-url', DEFAULT_BASE_URL])
        codex = configure.mapping(bridge, skill, 'reviewer_spec', 'codex', 'm', 'low')
        self.assertNotIn('--base-url', codex['argv'])


if __name__ == '__main__':
    unittest.main()
