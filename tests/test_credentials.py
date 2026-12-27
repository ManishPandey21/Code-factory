"""Model logins saved from the dashboard (credentials.py) and how agent runs pick them up."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import credentials  # noqa: E402
from ledger_view import server  # noqa: E402

TOKEN = 'sk-ant-oat01-' + 'a' * 40
API_KEY = 'sk-ant-api03-' + 'b' * 40
CODEX_KEY = 'sk-proj-' + 'c' * 40


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / 'cfg' / 'credentials.json'
        self.env = {credentials.ENV_PATH: str(self.file)}

    def test_save_reports_kind_and_time_but_never_the_value(self):
        data = credentials.save('claude', 'oauth_token', '  ' + TOKEN + '\n', self.env)
        self.assertNotIn(TOKEN, json.dumps(data))
        claude = next(p for p in data['providers'] if p['provider'] == 'claude')
        self.assertEqual(claude['saved']['kind'], 'oauth_token')
        self.assertEqual(claude['saved']['variable'], 'CLAUDE_CODE_OAUTH_TOKEN')
        self.assertTrue(claude['saved']['saved_at'])
        self.assertEqual(json.loads(self.file.read_text())['providers']['claude']['value'], TOKEN)
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.file.parent.stat().st_mode), 0o700)

    def test_one_login_per_provider_replacing_the_last(self):
        credentials.save('claude', 'oauth_token', TOKEN, self.env)
        credentials.save('claude', 'api_key', API_KEY, self.env)
        credentials.save('codex', 'api_key', CODEX_KEY, self.env)
        saved = json.loads(self.file.read_text())['providers']
        self.assertEqual(saved['claude']['kind'], 'api_key')
        self.assertEqual(saved['codex']['value'], CODEX_KEY)
        credentials.clear('claude', self.env)
        self.assertEqual(set(json.loads(self.file.read_text())['providers']), {'codex'})

    def test_bad_input_is_refused_without_echoing_it(self):
        cases = [('gemini', 'api_key', CODEX_KEY), ('codex', 'oauth_token', CODEX_KEY),
                 ('claude', 'api_key', 'short'), ('claude', 'api_key', 'has a space ' + 'x' * 30),
                 ('claude', 'api_key', TOKEN), ('claude', 'oauth_token', API_KEY), ('codex', 'api_key', None)]
        for provider, kind, value in cases:
            with self.subTest(provider=provider, kind=kind):
                with self.assertRaises(credentials.CredentialError) as error:
                    credentials.save(provider, kind, value, self.env)
                if isinstance(value, str) and len(value) > 10:
                    self.assertNotIn(value, str(error.exception))
        self.assertFalse(self.file.exists())

    def test_apply_fills_only_a_missing_login(self):
        credentials.save('claude', 'oauth_token', TOKEN, self.env)
        env = dict(self.env)
        self.assertEqual(credentials.apply(env, 'claude'), 'CLAUDE_CODE_OAUTH_TOKEN')
        self.assertEqual(env['CLAUDE_CODE_OAUTH_TOKEN'], TOKEN)
        env = dict(self.env, ANTHROPIC_API_KEY='from-the-shell')
        self.assertIsNone(credentials.apply(env, 'claude'))
        self.assertNotIn('CLAUDE_CODE_OAUTH_TOKEN', env)
        env = dict(self.env)
        self.assertIsNone(credentials.apply(env, 'codex'))       # nothing saved for codex
        self.assertIsNone(credentials.apply(env, 'scripted'))
        self.assertEqual(set(env), {credentials.ENV_PATH})

    def test_status_names_environment_variables_by_name_only(self):
        data = credentials.status(dict(self.env, OPENAI_API_KEY='sk-shell-secret'))
        codex = next(p for p in data['providers'] if p['provider'] == 'codex')
        self.assertEqual(codex['environment'], ['OPENAI_API_KEY'])
        self.assertNotIn('sk-shell-secret', json.dumps(data))

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name == 'posix', 'needs symlinks')
    def test_a_symlinked_file_is_refused(self):
        target = Path(self.tmp.name) / 'elsewhere.json'
        target.write_text('{}')
        self.file.parent.mkdir()
        self.file.symlink_to(target)
        with self.assertRaises(credentials.CredentialError):
            credentials.save('codex', 'api_key', CODEX_KEY, self.env)
        self.assertEqual(target.read_text(), '{}')
        self.assertIn('symlink', credentials.status(self.env)['problem'])

    def test_default_location_is_the_per_user_config_folder(self):
        # Patching os.name would break pathlib on Windows, so each platform checks its own rule.
        base = Path(self.tmp.name)
        env = {'APPDATA': str(base / 'appdata'), 'XDG_CONFIG_HOME': str(base / 'xdg')}
        expected = base / ('appdata' if os.name == 'nt' else 'xdg') / 'code-factory' / 'credentials.json'
        self.assertEqual(credentials.path(env), expected)
        self.assertEqual(credentials.path(dict(env, **self.env)), self.file)


class Bridge(unittest.TestCase):
    """agent_bridge puts the saved login into the run's environment, reviewers included."""

    def test_reviewer_gets_the_saved_token_and_the_log_names_only_the_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cred = tmp / 'credentials.json'
            credentials.save('claude', 'oauth_token', TOKEN, {credentials.ENV_PATH: str(cred)})
            bin_dir = tmp / 'bin'
            bin_dir.mkdir()
            fake = bin_dir / 'claude'
            fake.write_text('#!' + sys.executable + '\nimport json, os, sys\n'
                            f"assert os.environ.get('CLAUDE_CODE_OAUTH_TOKEN') == {TOKEN!r}, 'token missing'\n"
                            "sys.stdin.read()\n"
                            "print(json.dumps({'result': json.dumps({'verdict': 'PASS', 'findings': []})}))\n")
            fake.chmod(0o755)
            prompt = tmp / 'prompt.txt'
            prompt.write_text('review')
            env = {k: v for k, v in os.environ.items() if k not in ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN')}
            env.update({'PATH': str(bin_dir) + os.pathsep + env.get('PATH', ''), credentials.ENV_PATH: str(cred)})
            p = subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'claude', '--mode', 'reviewer',
                                '--model', 'claude-sonnet-5-6', '--prompt-file', str(prompt),
                                '--result-file', str(tmp / 'result.json')],
                               capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            self.assertIn('using the claude login saved in the dashboard (CLAUDE_CODE_OAUTH_TOKEN)', p.stderr)
            self.assertNotIn('no Claude login reaches', p.stderr)
            self.assertNotIn(TOKEN, p.stderr + p.stdout)
    if os.name != 'posix':
        test_reviewer_gets_the_saved_token_and_the_log_names_only_the_variable = unittest.skip('POSIX fake CLI')(
            test_reviewer_gets_the_saved_token_and_the_log_names_only_the_variable)


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {credentials.ENV_PATH: str(Path(self.tmp.name) / 'c.json')})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.httpd = server(Path(self.tmp.name), 0)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.httpd.server_port}'
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close(), self.thread.join()))

    def post(self, body, **headers):
        h = {'Content-Type': 'application/json', 'X-Factory-Write': '1', **headers}
        return urlopen(Request(self.base + '/api/credentials', data=json.dumps(body).encode(), headers=h))

    def test_save_then_status_never_returns_the_value(self):
        with self.post({'action': 'save', 'provider': 'codex', 'kind': 'api_key', 'value': CODEX_KEY}) as r:
            text = r.read().decode()
        self.assertNotIn(CODEX_KEY, text)
        with urlopen(self.base + '/api/credentials') as r:
            data = json.loads(r.read())
        self.assertNotIn(CODEX_KEY, json.dumps(data))
        self.assertEqual(next(p for p in data['providers'] if p['provider'] == 'codex')['saved']['kind'], 'api_key')
        with self.post({'action': 'clear', 'provider': 'codex'}) as r:
            self.assertIsNone(next(p for p in json.loads(r.read())['providers'] if p['provider'] == 'codex')['saved'])

    def test_a_bad_key_is_a_400_that_does_not_echo_it(self):
        with self.assertRaises(HTTPError) as error:
            self.post({'action': 'save', 'provider': 'claude', 'kind': 'api_key', 'value': TOKEN})
        self.assertEqual(error.exception.code, 400)
        self.assertNotIn(TOKEN, error.exception.read().decode())
        error.exception.close()

    def test_writes_from_another_site_or_without_the_header_are_refused(self):
        body = {'action': 'save', 'provider': 'codex', 'kind': 'api_key', 'value': CODEX_KEY}
        for headers in ({'X-Factory-Write': ''}, {'Origin': 'https://evil.example'}, {'Sec-Fetch-Site': 'same-site'},
                        {'Sec-Fetch-Site': 'cross-site'}, {'Host': 'evil.example'}, {'Content-Type': 'text/plain'}):
            with self.subTest(headers=headers):
                with self.assertRaises(HTTPError) as error:
                    self.post(body, **headers)
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
        self.assertFalse((Path(self.tmp.name) / 'c.json').exists())

    def test_the_settings_page_is_served_and_builds_no_html_from_strings(self):
        with urlopen(self.base + '/settings') as r:
            self.assertIn('settings.js', r.read().decode())
        with urlopen(self.base + '/settings.js') as r:
            js = r.read().decode()
        self.assertNotIn('innerHTML', js)
        self.assertIn("'X-Factory-Write': '1'", js)


if __name__ == '__main__':
    unittest.main()
