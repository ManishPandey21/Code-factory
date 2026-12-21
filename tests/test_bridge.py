import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
@unittest.skipUnless(os.name=='posix','Executable fixture uses POSIX shebang')
class BridgeTests(unittest.TestCase):
    def fixture_run(self, directory, provider, body, env=None, mode='reviewer'):
        fixture = directory / provider
        fixture.write_text('#!' + sys.executable + '\n' + body, encoding='utf-8')
        fixture.chmod(0o755)
        environment = dict(os.environ) if env is None else dict(env)
        environment['PATH'] = str(directory) + os.pathsep + environment.get('PATH', '')
        return subprocess.run([
            sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', provider,
            '--mode', mode, '--model', 'fixture', '--prompt-file', str(directory / 'prompt.txt'),
            '--result-file', str(directory / 'result.json')],
            env=environment, capture_output=True, text=True, encoding='utf-8')

    def profile_check(self, provider, fail=False):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'prompt.txt').write_text('Review independently', encoding='utf-8')
            original = d / 'original-home'
            original.mkdir()
            config = original / ('.codex' if provider == 'codex' else '.claude')
            config.mkdir()
            credential = 'auth.json' if provider == 'codex' else '.credentials.json'
            (config / credential).write_text('{"fixture":"not-a-real-secret"}', encoding='utf-8')
            for name in ('config.toml', 'settings.json', 'history.jsonl', 'AGENTS.md', 'CLAUDE.md'):
                (config / name).write_text('BUILDER MEMORY MUST NOT BE COPIED', encoding='utf-8')
            witness = d / 'witness.json'
            env = dict(os.environ)
            env.update({'HOME': str(original), 'USERPROFILE': str(original),
                        'CODEX_HOME': str(original / '.codex'), 'CLAUDE_CONFIG_DIR': str(original / '.claude'),
                        'CODEX_THREAD_ID': 'builder-session', 'CLAUDE_CODE_SESSION_ID': 'builder-session',
                        'PYTHONPATH': '/do-not-inherit', 'GITHUB_TOKEN': 'must-not-inherit',
                        'OPENAI_API_KEY': 'fixture-openai', 'ANTHROPIC_API_KEY': 'fixture-anthropic'})
            body = '''import json, os, stat, sys
from pathlib import Path
home = Path(os.environ['HOME'])
assert home != Path(ORIGINAL)
assert os.environ['USERPROFILE'] == str(home)
for key in ('CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'TMP', 'TEMP', 'TMPDIR'):
    assert Path(os.environ[key]).is_relative_to(home)
    assert Path(os.environ[key]).is_dir()
for key in ('CODEX_THREAD_ID', 'CLAUDE_CODE_SESSION_ID', 'PYTHONPATH', 'GITHUB_TOKEN'):
    assert key not in os.environ
config = Path(os.environ[CONFIG_KEY])
assert sorted(p.name for p in config.iterdir()) == [CREDENTIAL]
auth = config / CREDENTIAL
assert auth.read_text() == '{"fixture":"not-a-real-secret"}'
assert stat.S_IMODE(auth.stat().st_mode) == 0o600
Path(WITNESS).write_text(json.dumps({'home': str(home)}))
sys.stdin.read()
'''.replace('ORIGINAL', repr(str(original))).replace('CONFIG_KEY', repr('CODEX_HOME' if provider == 'codex' else 'CLAUDE_CONFIG_DIR')).replace('CREDENTIAL', repr(credential)).replace('WITNESS', repr(str(witness)))
            if fail:
                body += 'sys.exit(7)\n'
            elif provider == 'codex':
                body += "assert '--ephemeral' in sys.argv\nassert os.environ['OPENAI_API_KEY']=='fixture-openai'\nassert 'ANTHROPIC_API_KEY' not in os.environ\nPath(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('{}')\n"
            else:
                body += "assert '--no-session-persistence' in sys.argv\nassert os.environ['ANTHROPIC_API_KEY']=='fixture-anthropic'\nassert 'OPENAI_API_KEY' not in os.environ\nprint(json.dumps({'result':'{}'}))\n"
            p = self.fixture_run(d, provider, body, env)
            self.assertEqual(p.returncode, 7 if fail else 0, p.stdout + p.stderr)
            self.assertFalse(Path(json.loads(witness.read_text(encoding='utf-8'))['home']).exists())
            self.assertEqual((config / credential).read_text(encoding='utf-8'), '{"fixture":"not-a-real-secret"}')

    def test_codex_cold_profile(self): self.profile_check('codex')
    def test_claude_cold_profile(self): self.profile_check('claude')
    def test_failed_cli_cleans_profile(self): self.profile_check('codex', fail=True)

    def test_preexisting_result_and_symlink_rejected(self):
        for symlink in (False, True):
            with self.subTest(symlink=symlink), tempfile.TemporaryDirectory() as td:
                d = Path(td)
                (d / 'prompt.txt').write_text('Review', encoding='utf-8')
                final = d / 'result.json'
                if symlink:
                    final.symlink_to(d / 'missing-target')
                else:
                    final.write_text('stale', encoding='utf-8')
                p = self.fixture_run(d, 'codex', "raise RuntimeError('must never run')\n")
                self.assertEqual(p.returncode, 2)
                self.assertIn('Result path already exists', p.stderr)
                self.assertFalse((d / 'missing-target').exists())

    def test_result_planted_during_cli_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'prompt.txt').write_text('Review', encoding='utf-8')
            body = ('import sys\nfrom pathlib import Path\n'
                    f"Path({str(d / 'result.json')!r}).write_text('planted')\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('{}')\n")
            p = self.fixture_run(d, 'codex', body)
            self.assertEqual(p.returncode, 2)
            self.assertEqual((d / 'result.json').read_text(encoding='utf-8'), 'planted')

    def test_prompt_mutation_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'prompt.txt').write_text('Review', encoding='utf-8')
            body = ('import sys\nfrom pathlib import Path\n'
                    f"Path({str(d / 'prompt.txt')!r}).write_text('changed')\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('{}')\n")
            p = self.fixture_run(d, 'codex', body)
            self.assertEqual(p.returncode, 2)
            self.assertIn('Prompt changed', p.stderr)
            self.assertFalse((d / 'result.json').exists())

    def test_builder_environment_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'prompt.txt').write_text('Build', encoding='utf-8')
            env = dict(os.environ, INFRA_TEST_BUILDER='retained')
            body = ("import os,sys\nfrom pathlib import Path\n"
                    "assert os.environ['INFRA_TEST_BUILDER']=='retained'\n"
                    "assert sys.argv[sys.argv.index('--sandbox')+1]=='workspace-write'\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('Built')\n")
            p = self.fixture_run(d, 'codex', body, env, mode='builder')
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual(json.loads((d / 'result.json').read_text(encoding='utf-8')), {'summary': 'Built'})

    def overflow_setup(self, td):
        d = Path(td)
        (d / 'prompt.txt').write_text('Build', encoding='utf-8')
        return d

    def test_claude_overflow_writes_marker(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = ("import json\nprint(json.dumps({'type':'result','is_error':True,'result':'Prompt is too long'}))\n"
                    "raise SystemExit(1)\n")
            p = self.fixture_run(d, 'claude', body, mode='builder')
            self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
            marker = json.loads((d / 'result.overflow.json').read_text(encoding='utf-8'))
            self.assertEqual(marker['schema'], 1)
            self.assertEqual(marker['provider'], 'claude')
            self.assertIn('rompt is too long', marker['matched'])
            self.assertFalse((d / 'result.json').exists())

    def test_claude_is_error_with_zero_exit_also_overflows(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = ("import json\nprint(json.dumps({'is_error':True,'result':'The context window is full'}))\n")
            p = self.fixture_run(d, 'claude', body, mode='builder')
            self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
            self.assertTrue((d / 'result.overflow.json').exists())

    def test_codex_overflow_writes_marker(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = "import sys\nprint('error: context_length_exceeded')\nraise SystemExit(1)\n"
            p = self.fixture_run(d, 'codex', body, mode='builder')
            self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
            marker = json.loads((d / 'result.overflow.json').read_text(encoding='utf-8'))
            self.assertEqual((marker['provider'], marker['matched']), ('codex', 'context_length_exceeded'))
            self.assertIn('context_length_exceeded', p.stdout)

    def raw_bridge(self, d, provider, body, mode='builder', **kw):
        fixture = d / provider
        fixture.write_text('#!' + sys.executable + '\n' + body, encoding='utf-8')
        fixture.chmod(0o755)
        env = dict(os.environ, PATH=str(d) + os.pathsep + os.environ.get('PATH', ''))
        args = [sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', provider, '--mode', mode,
                '--model', 'fixture', '--prompt-file', str(d / 'prompt.txt'), '--result-file', str(d / 'result.json')]
        return args, env

    def test_codex_invalid_utf8_output_reaches_log(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = ("import sys\nfrom pathlib import Path\nsys.stdin.read()\n"
                    "sys.stdout.buffer.write(b'ok \\xff\\xfe \\xe2\\x9c\\x93 done\\n')\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('Built')\n")
            args, env = self.raw_bridge(d, 'codex', body)
            p = subprocess.run(args, env=env, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr[-2000:])
            self.assertIn(b'ok \xff\xfe \xe2\x9c\x93 done', p.stdout)
            self.assertEqual(json.loads((d / 'result.json').read_text(encoding='utf-8')), {'summary': 'Built'})

    def test_codex_invalid_utf8_overflow_still_detected(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = "import sys\nsys.stdout.buffer.write(b'ok \\xff\\xfe context_length_exceeded')\nraise SystemExit(1)\n"
            args, env = self.raw_bridge(d, 'codex', body)
            p = subprocess.run(args, env=env, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 3, p.stderr[-2000:])
            marker = json.loads((d / 'result.overflow.json').read_text(encoding='utf-8'))
            self.assertEqual(marker['matched'], 'context_length_exceeded')

    def test_codex_overflow_text_early_in_output_is_not_overflow(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            body = ("print('cat agent_bridge.py: CODEX_OVERFLOW = context_length_exceeded')\n"
                    "for i in range(400): print('other output line %04d ' % i + 'x' * 40)\n"
                    "raise SystemExit(1)\n")
            args, env = self.raw_bridge(d, 'codex', body)
            p = subprocess.run(args, env=env, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 1, p.stderr[-2000:])
            self.assertFalse((d / 'result.overflow.json').exists())
            self.assertIn(b'context_length_exceeded', p.stdout)

    def test_codex_output_streams_before_exit(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            go = d / 'go'
            body = ("import sys,time\nfrom pathlib import Path\nsys.stdin.read()\nprint('early', flush=True)\n"
                    f"go = Path({str(go)!r})\n"
                    "deadline = time.time() + 20\n"
                    "while not go.exists() and time.time() < deadline: time.sleep(0.05)\n"
                    "if not go.exists(): raise SystemExit(1)\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('Built')\n")
            args, env = self.raw_bridge(d, 'codex', body)
            with subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                first = proc.stdout.readline()
                go.write_text('', encoding='utf-8')
                rest, err = proc.communicate(timeout=60)
            self.assertEqual(first, b'early\n')
            self.assertEqual(proc.returncode, 0, err[-2000:])

    def test_codex_large_prompt_and_output_do_not_deadlock(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            (d / 'prompt.txt').write_text('p' * 2_000_000, encoding='utf-8')
            body = ("import sys\nfrom pathlib import Path\n"
                    "sys.stdout.write('o' * 2_000_000)\nsys.stdout.flush()\n"
                    "assert len(sys.stdin.read()) == 2_000_000\n"
                    "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('Built')\n")
            args, env = self.raw_bridge(d, 'codex', body)
            p = subprocess.run(args, env=env, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.count(b'o'), 2_000_000)

    def test_ordinary_failure_writes_no_marker(self):
        for provider in ('claude', 'codex'):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as td:
                d = self.overflow_setup(td)
                body = "print('something else broke')\nraise SystemExit(1)\n"
                p = self.fixture_run(d, provider, body, mode='builder')
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertFalse((d / 'result.overflow.json').exists())

    def test_existing_overflow_marker_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            (d / 'result.overflow.json').write_text('stale', encoding='utf-8')
            p = self.fixture_run(d, 'codex', "raise RuntimeError('must never run')\n", mode='builder')
            self.assertEqual(p.returncode, 2)
            self.assertIn('Overflow marker path already exists', p.stderr)

    def test_strict_claude_overflow_records_prompt_too_long(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            fixture = d / 'claude'
            fixture.write_text('#!' + sys.executable + '\nimport json\nprint(json.dumps({"type":"result","is_error":True,'
                               '"result":"Prompt is too long"}))\nraise SystemExit(1)\n', encoding='utf-8')
            fixture.chmod(0o755)
            env = dict(os.environ, PATH=str(d) + os.pathsep + os.environ['PATH'])
            p = subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'claude', '--mode', 'builder',
                                '--model', 'claude-opus-4-1-20250805', '--effort', 'high', '--strict-routing',
                                '--prompt-file', str(d / 'prompt.txt'), '--result-file', str(d / 'result.json')],
                               env=env, capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
            evidence = json.loads((d / 'result.routing.json').read_text(encoding='utf-8'))
            self.assertEqual(evidence['outcome'], 'prompt_too_long')
            self.assertEqual(evidence['cli_exit_code'], 1)
            self.assertEqual(evidence['exit_code'], 3)
            self.assertTrue((d / 'result.overflow.json').exists())

    def strict_claude(self, d, body):
        fixture = d / 'claude'
        fixture.write_text('#!' + sys.executable + '\n' + body, encoding='utf-8')
        fixture.chmod(0o755)
        env = dict(os.environ, PATH=str(d) + os.pathsep + os.environ['PATH'])
        return subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'claude', '--mode', 'builder',
                               '--model', 'claude-opus-4-1-20250805', '--effort', 'high', '--strict-routing',
                               '--prompt-file', str(d / 'prompt.txt'), '--result-file', str(d / 'result.json')],
                              env=env, capture_output=True, text=True, encoding='utf-8')

    def test_cli_exit_code_survives_an_error_after_the_cli_returned(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            # The bridge cannot write its transcript (the path is taken), so it raises after the CLI exited 5.
            (d / 'result.transcript.jsonl').write_text('taken', encoding='utf-8')
            p = self.strict_claude(d, 'import sys\nsys.stdin.read()\nprint("not json")\nraise SystemExit(5)\n')
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            evidence = json.loads((d / 'result.routing.json').read_text(encoding='utf-8'))
            self.assertEqual(evidence['outcome'], 'error')
            self.assertEqual(evidence['cli_exit_code'], 5)

    def test_routing_refused_evidence_has_no_cli_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            d = self.overflow_setup(td)
            fixture = d / 'claude'
            fixture.write_text('#!' + sys.executable + '\nraise RuntimeError("must never run")\n', encoding='utf-8')
            fixture.chmod(0o755)
            p = subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'claude', '--mode', 'builder',
                                '--model', 'opus', '--effort', 'high', '--strict-routing',
                                '--prompt-file', str(d / 'prompt.txt'), '--result-file', str(d / 'result.json')],
                               env=dict(os.environ, PATH=str(d) + os.pathsep + os.environ['PATH']),
                               capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            evidence = json.loads((d / 'result.routing.json').read_text(encoding='utf-8'))
            self.assertEqual(evidence['outcome'], 'routing_refused')
            self.assertNotIn('cli_exit_code', evidence)

    def test_cli_exit_3_without_overflow_is_cli_failed(self):
        for provider in ('claude', 'codex'):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as td:
                d = self.overflow_setup(td)
                fixture = d / provider
                fixture.write_text('#!' + sys.executable + '\nimport sys\nsys.stderr.write("license server unreachable")\n'
                                   'raise SystemExit(3)\n', encoding='utf-8')
                fixture.chmod(0o755)
                env = dict(os.environ, PATH=str(d) + os.pathsep + os.environ['PATH'])
                model = 'claude-opus-4-1-20250805' if provider == 'claude' else 'gpt-5'
                effort = 'high'
                for strict in (True, False):
                    for name in ('result.json', 'result.routing.json'):
                        (d / name).unlink(missing_ok=True)
                    cmd = [sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', provider, '--mode', 'builder',
                           '--model', model, '--effort', effort, '--prompt-file', str(d / 'prompt.txt'),
                           '--result-file', str(d / 'result.json')]
                    if strict:
                        cmd.append('--strict-routing')
                    p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding='utf-8')
                    self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                    self.assertFalse((d / 'result.overflow.json').exists())
                    if strict:
                        evidence = json.loads((d / 'result.routing.json').read_text(encoding='utf-8'))
                        self.assertEqual(evidence['outcome'], 'cli_failed')
                        self.assertEqual(evidence['cli_exit_code'], 3)
                        self.assertEqual(evidence['exit_code'], 1)

    def test_compactor_mode_returns_summary_and_refuses_grants(self):
        for provider in ('claude', 'codex'):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as td:
                d = self.overflow_setup(td)
                if provider == 'codex':
                    body = ("import sys\nfrom pathlib import Path\nprompt = sys.stdin.read()\n"
                            "assert 'Transport override' not in prompt\n"
                            "assert sys.argv[sys.argv.index('--sandbox')+1]=='read-only'\n"
                            "Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('short summary')\n")
                else:
                    body = ("import json,sys\nassert 'Transport override' not in sys.stdin.read()\n"
                            "assert sys.argv[sys.argv.index('--permission-mode')+1]=='plan'\n"
                            "print(json.dumps({'is_error': False, 'result': 'short summary'}))\n")
                p = self.fixture_run(d, provider, body, mode='compactor')
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertEqual(json.loads((d / 'result.json').read_text(encoding='utf-8')), {'summary': 'short summary'})
        for flag in (['--allow-command', 'x'], ['--read-dir', '/tmp']):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as td:
                d = self.overflow_setup(td)
                (d / 'codex').write_text('#!' + sys.executable + '\nraise RuntimeError("must never run")\n', encoding='utf-8')
                (d / 'codex').chmod(0o755)
                p = subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'codex', '--mode', 'compactor',
                                    '--model', 'fixture', '--prompt-file', str(d / 'prompt.txt'),
                                    '--result-file', str(d / 'result.json'), *flag],
                                   env=dict(os.environ, PATH=str(d) + os.pathsep + os.environ['PATH']),
                                   capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn('the compactor gets no tool grants', p.stderr)

    def check(self,provider,broken=False):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td); prompt=d/'prompt.txt';prompt.write_text('Review the candidate', encoding='utf-8')
            final=d/'result.json'
            fixture=d/provider
            body="""import json,sys
from pathlib import Path
prompt=sys.stdin.read()
assert 'Transport override' in prompt
assert not any('bypass' in a for a in sys.argv)
data={'verdict':'PASS','reviewed_head':'abc','base':'def','findings':[]}
"""
            if provider=='codex':
                body+="assert sys.argv[sys.argv.index('--sandbox')+1]=='read-only'\nPath(sys.argv[sys.argv.index('--output-last-message')+1]).write_text("+repr('not json' if broken else json.dumps({'verdict':'PASS','reviewed_head':'abc','base':'def','findings':[]}))+ ")\n"
            else:
                body+="assert sys.argv[sys.argv.index('--permission-mode')+1]=='plan'\nprint(json.dumps({'is_error': "+repr(broken)+",'result':json.dumps(data)}))\n"
            fixture.write_text('#!'+sys.executable+'\n'+body, encoding='utf-8');fixture.chmod(0o755)
            env=dict(os.environ);env['PATH']=str(d)+os.pathsep+env['PATH']
            p=subprocess.run([sys.executable,str(ROOT/'agent_bridge.py'),'--provider',provider,'--mode','reviewer','--model','fixture','--prompt-file',str(prompt),'--result-file',str(final)],env=env,capture_output=True,text=True, encoding='utf-8')
            self.assertEqual(p.returncode,2 if broken else 0,p.stdout+p.stderr)
            if not broken: self.assertEqual(json.loads(final.read_text(encoding='utf-8'))['verdict'],'PASS')
    def test_codex_final(self):self.check('codex')
    def test_claude_final(self):self.check('claude')
    def test_codex_invalid_json(self):self.check('codex',True)
    def test_claude_error(self):self.check('claude',True)


class ResolveCliTests(unittest.TestCase):
    """Windows npm installs a claude.cmd shim that subprocess without a shell cannot launch by bare name."""

    def setUp(self):
        sys.path.insert(0, str(ROOT))
        import agent_bridge
        self.resolve = agent_bridge.resolve_cli

    def test_uses_the_path_of_the_given_environment(self):
        with tempfile.TemporaryDirectory() as td:
            name = 'claude.cmd' if os.name == 'nt' else 'claude'
            shim = Path(td) / name
            shim.write_text('@echo off\n' if os.name == 'nt' else '#!/bin/sh\n', encoding='utf-8')
            shim.chmod(0o755)
            found = self.resolve('claude', {'PATH': td, 'PATHEXT': '.COM;.EXE;.BAT;.CMD'})
            self.assertEqual(Path(found).resolve(), shim.resolve())

    def test_missing_cli_keeps_the_bare_name(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(self.resolve('claude', {'PATH': td}), 'claude')


@unittest.skipUnless(os.name == 'posix', 'Executable fixture uses POSIX shebang')
class ReviewerLoginDiagnosticsTests(unittest.TestCase):
    def run_reviewer(self, env_extra, credential=False):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'prompt.txt').write_text('Review independently', encoding='utf-8')
            home = d / 'home'
            (home / '.claude').mkdir(parents=True)
            if credential:
                (home / '.claude' / '.credentials.json').write_text('{"fixture":"x"}', encoding='utf-8')
            fixture = d / 'claude'
            fixture.write_text('#!' + sys.executable + '\nimport json, sys\nsys.stdin.read()\n'
                               'print(json.dumps({"type": "result", "is_error": True, '
                               '"result": "Not logged in \\u00b7 Please run /login"}))\nsys.exit(1)\n', encoding='utf-8')
            fixture.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k not in ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN')}
            env.update({'HOME': str(home), 'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                        'PATH': str(d) + os.pathsep + env.get('PATH', '')}, **env_extra)
            return subprocess.run([sys.executable, str(ROOT / 'agent_bridge.py'), '--provider', 'claude',
                                   '--mode', 'reviewer', '--model', 'fixture', '--prompt-file', str(d / 'prompt.txt'),
                                   '--result-file', str(d / 'result.json')],
                                  env=env, capture_output=True, text=True, encoding='utf-8')

    def test_failed_cli_output_reaches_the_log(self):
        p = self.run_reviewer({}, credential=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn('claude exited 1: Not logged in', p.stderr)
        self.assertNotIn('no Claude login reaches', p.stderr)

    def test_warns_when_no_login_reaches_the_reviewer(self):
        p = self.run_reviewer({})
        self.assertIn('no Claude login reaches the reviewer profile', p.stderr)
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', p.stderr)

    def test_token_counts_as_a_login(self):
        p = self.run_reviewer({'CLAUDE_CODE_OAUTH_TOKEN': 'fixture-token'})
        self.assertNotIn('no Claude login reaches', p.stderr)
