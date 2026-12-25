"""Golden record of what agent_bridge.py does for each provider, mode and routing setting.

Each case runs the bridge against fake CLIs in a fixed environment and records the exact
command line, the environment and stdin each CLI received, the bridge's exit code and output,
and every file it wrote (result, routing evidence, overflow marker, transcript). Temporary paths
are replaced by placeholders and timestamps are dropped. The record in
tests/fixtures/bridge-golden.json was taken before the provider code moved into providers/;
the move must leave it unchanged. To re-record after an intended change, run this module with
UPDATE_BRIDGE_GOLDEN=1 and review the diff.

Fixtures are fake CLIs; nothing here calls a model provider.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'tests' / 'fixtures' / 'bridge-golden.json'
MODEL = 'claude-opus-4-1-20250805'

# Both fakes record argv, the whole environment and stdin, then answer as the knobs say.
FAKE = r'''
import json, os, sys
from pathlib import Path
knobs = json.loads(Path(KNOBS).read_text())
prompt = sys.stdin.read()
Path(knobs['witness']).write_text(json.dumps({'argv': sys.argv[1:], 'env': dict(os.environ), 'stdin': prompt}))
if NAME == 'codex':
    if knobs.get('exit'):
        print(knobs.get('say', 'boom'))
        sys.exit(knobs['exit'])
    Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text(knobs.get('result', 'built'))
    print('codex log line')
    sys.exit(0)
model = sys.argv[sys.argv.index('--model') + 1]
served = knobs.get('served', model)
fail = knobs.get('fail')
env = {'type': 'result', 'is_error': bool(fail), 'result': fail or knobs.get('result', 'done'),
       'modelUsage': {} if fail else {served: {'inputTokens': 10, 'outputTokens': 5, 'costUSD': 0.01}},
       'duration_ms': 1200, 'num_turns': 3, 'total_cost_usd': 0.01, 'stop_reason': 'end_turn',
       'permission_denials': [{'tool_name': 'Bash', 'tool_input': {'command': 'npm ci'}}]}
if sys.argv[sys.argv.index('--output-format') + 1] == 'stream-json':
    print(json.dumps({'type': 'system', 'subtype': 'init', 'model': model, 'mcp_servers': []}))
    print(json.dumps({'type': 'assistant', 'message': {'model': served}}))
print(json.dumps(env))
sys.exit(1 if fail else 0)
'''

REVIEW = '{"verdict": "PASS", "findings": []}'
CASES = {
    'claude-builder-plain': dict(provider='claude', mode='builder'),
    'claude-builder-strict': dict(provider='claude', mode='builder', strict=True),
    'claude-builder-strict-grants': dict(provider='claude', mode='builder', strict=True, grants=True),
    'claude-reviewer-plain': dict(provider='claude', mode='reviewer', knobs={'result': REVIEW}),
    'claude-reviewer-strict': dict(provider='claude', mode='reviewer', strict=True, knobs={'result': REVIEW}),
    'claude-compactor-strict': dict(provider='claude', mode='compactor', strict=True),
    'claude-strict-substituted-model': dict(provider='claude', mode='builder', strict=True,
                                            knobs={'served': 'claude-sonnet-4-5-20250929'}),
    'claude-strict-alias-refused': dict(provider='claude', mode='builder', strict=True, model='opus'),
    'claude-overflow': dict(provider='claude', mode='reviewer', strict=True, knobs={'fail': 'Prompt is too long'}),
    'claude-cli-error': dict(provider='claude', mode='builder', knobs={'fail': 'Something broke'}),
    'codex-builder-plain': dict(provider='codex', mode='builder', model='gpt-5-codex'),
    'codex-builder-strict-grants': dict(provider='codex', mode='builder', strict=True, grants=True,
                                        model='gpt-5-codex'),
    'codex-reviewer-strict': dict(provider='codex', mode='reviewer', strict=True, model='gpt-5-codex',
                                  knobs={'result': REVIEW}),
    'codex-compactor-plain': dict(provider='codex', mode='compactor', model='gpt-5-codex'),
    'codex-strict-effort-refused': dict(provider='codex', mode='builder', strict=True, model='gpt-5-codex',
                                        effort='max'),
    'codex-overflow': dict(provider='codex', mode='builder', strict=True, model='gpt-5-codex',
                           knobs={'exit': 1, 'say': 'error: context_length_exceeded'}),
    'codex-cli-error': dict(provider='codex', mode='builder', model='gpt-5-codex', knobs={'exit': 3, 'say': 'nope'}),
}
TIMES = ('started_at', 'finished_at')


@unittest.skipUnless(os.name == 'posix', 'Executable fixture uses POSIX shebang')
class BridgeGoldenTests(unittest.TestCase):
    maxDiff = None

    def run_case(self, case):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp).resolve()
            bin_dir, home, work = d / 'bin', d / 'home', d / 'work'
            for folder in (bin_dir, home / '.claude', home / '.codex', work / 'skills', d / 'tmp'):
                folder.mkdir(parents=True)
            (home / '.claude' / '.credentials.json').write_text('{"claude": "login"}')
            (home / '.codex' / 'auth.json').write_text('{"codex": "login"}')
            for name in ('claude', 'codex'):
                f = bin_dir / name
                f.write_text('#!' + sys.executable + '\n' + FAKE.replace('KNOBS', repr(str(d / 'knobs.json')))
                             .replace('NAME', repr(name)), encoding='utf-8')
                f.chmod(0o755)
            witness = d / 'witness.json'
            (d / 'knobs.json').write_text(json.dumps({'witness': str(witness), **case.get('knobs', {})}))
            prompt = work / 'prompt.md'
            prompt.write_text('Build the thing.\n', encoding='utf-8')
            result = work / 'result.json'
            argv = [sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', case['provider'],
                    '--mode', case['mode'], '--model', case.get('model', MODEL),
                    '--prompt-file', str(prompt), '--result-file', str(result)]
            if case.get('strict'):
                argv += ['--strict-routing', '--effort', case.get('effort', 'high')]
            if case.get('grants'):
                argv += ['--read-dir', str(work / 'skills'), '--allow-command', 'python3 -m unittest']
            env = {'PATH': f'{bin_dir}:/usr/bin:/bin', 'HOME': str(home), 'LANG': 'C.UTF-8', 'TMPDIR': str(d / 'tmp'),
                   'ANTHROPIC_MODEL': 'remapped', 'ANTHROPIC_DEFAULT_OPUS_MODEL': 'remapped-opus',
                   'ANTHROPIC_API_KEY': 'sk-ant-test', 'OPENAI_API_KEY': 'sk-openai-test',
                   'HTTPS_PROXY': 'http://proxy.test:3128', 'UNRELATED_SECRET': 'keep-out'}
            proc = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, encoding='utf-8',
                                  timeout=120)
            norm = self.normalizer(d)
            record = {'exit': proc.returncode, 'stdout': norm(proc.stdout), 'stderr': norm(proc.stderr)}
            if witness.exists():
                seen = json.loads(witness.read_text())
                record['cli'] = {'argv': [norm(a) for a in seen['argv']], 'stdin': seen['stdin'],
                                 'env': {k: norm(v) for k, v in sorted(seen['env'].items())
                                         if k not in ('PWD', 'OLDPWD', 'SHLVL', '_', 'LC_CTYPE')
                                         and not k.startswith('__CF_')}}  # macOS adds __CF_USER_TEXT_ENCODING
            files = {}
            for path in sorted(work.iterdir()):
                if path.is_file() and path.name != 'prompt.md':
                    text = path.read_text(encoding='utf-8')
                    if path.suffix == '.json':
                        data = json.loads(text)
                        for key in TIMES:
                            data.pop(key, None)
                        text = json.loads(norm(json.dumps(data, sort_keys=True)))
                    else:
                        text = norm(text)
                    files[path.name] = text
            record['files'] = files
            return record

    @staticmethod
    def normalizer(d):
        patterns = [(re.compile(re.escape(str(d))), '<D>'),
                    (re.compile(re.escape(sys.executable)), '<PY>'),
                    (re.compile(r'<D>/tmp/infra-(cold-profile|final|memory-mcp)-[A-Za-z0-9_]+'), r'<TMP:\1>')]

        def norm(value):
            for pattern, replacement in patterns:
                value = pattern.sub(replacement, value)
            return value
        return norm

    def test_bridge_behaviour_matches_the_golden_record(self):
        actual = {name: self.run_case(case) for name, case in CASES.items()}
        if os.environ.get('UPDATE_BRIDGE_GOLDEN'):
            GOLDEN.write_text(json.dumps(actual, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        expected = json.loads(GOLDEN.read_text(encoding='utf-8'))
        self.assertEqual(sorted(actual), sorted(expected))
        for name in CASES:
            with self.subTest(name):
                self.assertEqual(actual[name], expected[name])


if __name__ == '__main__':
    unittest.main()
