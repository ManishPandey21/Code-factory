"""The scripted provider: a fixture stands in for an agent, is never shown as AI, and never passes as AI review."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import approval_policy  # noqa: E402
import review_policy  # noqa: E402
from core.config import config  # noqa: E402
from core.errors import FactoryError  # noqa: E402
import evidence  # noqa: E402
from cli.publication import scripted_notice  # noqa: E402
from providers import PROVIDERS  # noqa: E402
from runtime import protected  # noqa: E402

BRIDGE = ROOT / 'agent_bridge.py'
FIXTURE = '''import json, os, sys
prompt = sys.stdin.read()
print('fixture log line', file=sys.stderr)
if os.environ.get('FIXTURE_FAIL'):
    print('fixture says no')
    sys.exit(4)
if sys.argv[1] == 'reviewer':
    print(json.dumps({'verdict': 'PASS', 'findings': [], 'home': os.environ.get('HOME'), 'chars': len(prompt)}))
else:
    print('built from ' + str(len(prompt)) + ' characters')
'''
RISK = {'minimum_level': 'low', 'human_review_levels': ['high', 'critical'], 'path_levels': []}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.script = self.dir / 'fixture.py'
        self.script.write_text(FIXTURE, encoding='utf-8')
        self.prompt = self.dir / 'prompt.txt'
        self.prompt.write_text('Do the fixture thing.', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def bridge(self, *extra, mode='reviewer', env=None, result='result.json'):
        import os
        return subprocess.run([sys.executable, str(BRIDGE), '--provider', 'scripted', '--mode', mode,
                               '--prompt-file', str(self.prompt), '--result-file', str(self.dir / result), *extra],
                              capture_output=True, text=True, encoding='utf-8', cwd=self.dir,
                              env={**os.environ, **(env or {})})

    def receipt(self, result='result.json'):
        return json.loads((self.dir / result.replace('.json', '.routing.json')).read_text(encoding='utf-8'))

    def test_a_run_is_recorded_as_scripted_with_nothing_fabricated(self):
        for mode in ('reviewer', 'builder'):
            with self.subTest(mode):
                result = mode + '.json'
                proc = self.bridge('--script', str(self.script), mode=mode, result=result)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('fixture log line', proc.stderr)   # stderr reaches the run log
                data = self.receipt(result)
                self.assertEqual({k: data[k] for k in ('provider', 'mode', 'ai_generated', 'model', 'token_usage',
                                                       'requested_model', 'requested_effort', 'served_models_verified',
                                                       'outcome', 'exit_code')},
                                 {'provider': 'scripted', 'mode': mode, 'ai_generated': False,
                                  'model': 'not_applicable', 'token_usage': 'not_applicable',
                                  'requested_model': None, 'requested_effort': None,
                                  'served_models_verified': False, 'outcome': 'ok', 'exit_code': 0})
                self.assertEqual(data['script'], {'path': str(self.script),
                                                  'sha256': hashlib.sha256(self.script.read_bytes()).hexdigest()})
                self.assertNotIn('served_models', data)
                self.assertNotIn('total_cost_usd', data)
        review = json.loads((self.dir / 'reviewer.json').read_text(encoding='utf-8'))
        self.assertEqual(review['verdict'], 'PASS')
        self.assertIn('infra-cold-profile-', review['home'])   # a reviewer gets the same disposable profile
        builder = json.loads((self.dir / 'builder.json').read_text(encoding='utf-8'))
        self.assertTrue(builder['summary'].startswith('built from'))

    def test_a_failing_fixture_fails_like_a_cli(self):
        # A builder inherits the environment (a reviewer's profile would drop FIXTURE_FAIL).
        proc = self.bridge('--script', str(self.script), mode='builder', env={'FIXTURE_FAIL': '1'})
        self.assertEqual(proc.returncode, 4)
        self.assertIn('scripted exited 4: fixture says no', proc.stderr)
        self.assertFalse((self.dir / 'result.json').exists())
        data = self.receipt()
        self.assertEqual((data['outcome'], data['exit_code'], data['ai_generated']), ('cli_failed', 4, False))

    def test_model_routing_and_tool_flags_are_refused(self):
        for extra in (['--model', 'claude-opus-4-1'], ['--effort', 'high'], ['--strict-routing'],
                      ['--read-dir', str(self.dir)]):
            with self.subTest(extra):
                proc = self.bridge('--script', str(self.script), *extra)
                self.assertEqual(proc.returncode, 2)
                self.assertIn('not an AI model', proc.stderr)
                self.assertFalse((self.dir / 'result.json').exists())
        for extra in (['--allow-command', 'python3'], ['--memory-outbox', str(self.dir)],
                      ['--skill-outbox', str(self.dir)], ['--evidence-file', str(self.dir / 'elsewhere.json')]):
            with self.subTest(extra):
                proc = self.bridge('--script', str(self.script), *extra, mode='builder')
                self.assertEqual(proc.returncode, 2)
                self.assertIn('not an AI model', proc.stderr)
        proc = self.bridge('--script', str(self.script), mode='compactor')
        self.assertIn('--mode compactor is refused', proc.stderr)

    def test_a_fixture_that_changes_while_it_runs_fails(self):
        self.script.write_text(FIXTURE + 'open(__file__, "a").write("# changed\\n")\n', encoding='utf-8')
        proc = self.bridge('--script', str(self.script), mode='builder')
        self.assertEqual(proc.returncode, 2)
        self.assertIn('fixture changed during the run', proc.stderr)
        self.assertEqual(self.receipt()['outcome'], 'error')

    def test_an_abbreviated_flag_still_leaves_a_scripted_receipt_where_the_factory_looks(self):
        # argparse accepts --prov for --provider: the factory does not see a scripted command,
        # but the receipt it finds says scripted, so the run is refused instead of passing as AI work.
        import os
        proc = subprocess.run([sys.executable, str(BRIDGE), '--prov', 'scripted', '--mode', 'reviewer',
                               '--scr', str(self.script), '--prompt-file', str(self.prompt),
                               '--result-file', str(self.dir / 'result.json')],
                              capture_output=True, text=True, encoding='utf-8', cwd=self.dir, env=dict(os.environ))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        spec = {'argv': ['python3', str(BRIDGE), '--prov', 'scripted', '--scr', str(self.script)]}
        self.assertFalse(review_policy.scripted_command(spec))
        with self.assertRaisesRegex(FactoryError, 'does not match the scripted command'):
            evidence.routing_evidence(self.dir / 'result.json', spec)

    def test_the_script_must_be_an_absolute_regular_file(self):
        link = self.dir / 'link.py'
        link.symlink_to(self.script)
        for extra in ([], ['--script', 'fixture.py'], ['--script', str(self.dir / 'missing.py')],
                      ['--script', str(link)]):
            with self.subTest(extra):
                proc = self.bridge(*extra)
                self.assertEqual(proc.returncode, 2)
                self.assertIn('needs --script', proc.stderr)

    def test_ai_providers_still_need_a_model_and_take_no_script(self):
        base = [sys.executable, str(BRIDGE), '--provider', 'claude', '--mode', 'reviewer',
                '--prompt-file', str(self.prompt), '--result-file', str(self.dir / 'r.json')]
        proc = subprocess.run(base, capture_output=True, text=True, encoding='utf-8')
        self.assertIn('--model is required for --provider claude', proc.stderr)
        proc = subprocess.run(base + ['--model', 'm', '--script', str(self.script)], capture_output=True, text=True,
                              encoding='utf-8')
        self.assertIn('--script is for --provider scripted only', proc.stderr)

    def test_the_provider_runs_no_model(self):
        p = PROVIDERS['scripted']
        self.assertFalse(p.is_ai)
        self.assertTrue(all(q.is_ai for name, q in PROVIDERS.items() if name != 'scripted'))


def scripted_spec(mode='reviewer', **extra):
    return {'argv': [sys.executable, str(BRIDGE), '--provider', 'scripted', '--mode', mode, '--script', '/x.py',
                     '--prompt-file', '{prompt_file}', '--result-file', '{result_file}'],
            'stdin_prompt': False, 'provider': 'scripted', **extra}


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / '.infra-factory').mkdir()
        ai = {'argv': ['claude', '-p'], 'stdin_prompt': True, 'model': '', 'primary_skill': ''}
        self.base = {'version': 1, 'base_ref': 'main', 'max_parallel': 1, 'timeout_seconds': 60, 'checks': [],
                     'verification': {}, 'commands': {'backend': ai, 'frontend': ai, 'critical': ai, 'reviewer': ai}}

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, commands=None, **top):
        c = dict(self.base, **top)
        c['commands'] = dict(c['commands'], **(commands or {}))
        (self.repo / '.infra-factory/config.json').write_text(json.dumps(c), encoding='utf-8')
        return config(self.repo)

    def test_a_scripted_builder_needs_no_opt_in(self):
        self.load({'backend': scripted_spec('builder')})

    def test_scripted_reviews_need_the_explicit_opt_in(self):
        for role in ('reviewer', 'reviewer_security', 'risk_assessor'):
            with self.subTest(role), self.assertRaisesRegex(FactoryError, 'not an independent AI review'):
                self.load({role: scripted_spec()})
        self.load({'reviewer': scripted_spec(), 'risk_assessor': scripted_spec()}, scripted_reviews=True)
        with self.assertRaisesRegex(FactoryError, 'scripted_reviews must be true or false'):
            self.load(scripted_reviews='yes')

    def test_a_scripted_command_claims_no_model_and_names_its_provider(self):
        for spec, message in ((scripted_spec('builder', model='scripted'), 'leave model empty'),
                              (scripted_spec('builder', effort='high'), 'leave effort empty'),
                              (dict(scripted_spec('builder'), provider='claude'), 'must be "scripted"'),
                              ({k: v for k, v in scripted_spec('builder').items() if k != 'provider'},
                               'must be "scripted"'),
                              (dict(scripted_spec('builder'), argv=scripted_spec()['argv'] + ['--strict-routing']),
                               'strict routing')):
            with self.subTest(message), self.assertRaisesRegex(FactoryError, message):
                self.load({'backend': spec})

    def test_claude_and_codex_commands_are_unaffected(self):
        codex = {'argv': ['codex', 'exec', '-'], 'stdin_prompt': True, 'model': 'gpt-5', 'primary_skill': ''}
        self.load({'reviewer': codex, 'risk_assessor': codex})


class RoutingEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.result = Path(self.tmp.name) / 'review-result.json'

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, **data):
        receipt = {'schema': 1, 'provider': 'scripted', 'outcome': 'ok', 'exit_code': 0, 'ai_generated': False,
                   'model': 'not_applicable', 'token_usage': 'not_applicable',
                   'script': {'path': '/x.py', 'sha256': 'ab'}, **data}
        self.result.with_name('review-result.routing.json').write_text(json.dumps(receipt), encoding='utf-8')

    def test_a_scripted_receipt_is_kept_with_its_labels(self):
        self.write()
        got = evidence.routing_evidence(self.result, scripted_spec())
        self.assertEqual({k: got[k] for k in ('provider', 'ai_generated', 'model', 'token_usage', 'script',
                                              'requested_model', 'served_models_verified')},
                         {'provider': 'scripted', 'ai_generated': False, 'model': 'not_applicable',
                          'token_usage': 'not_applicable', 'script': {'path': '/x.py', 'sha256': 'ab'},
                          'requested_model': None, 'served_models_verified': False})

    def test_a_scripted_command_must_leave_a_matching_receipt(self):
        with self.assertRaisesRegex(FactoryError, 'Missing routing evidence'):
            evidence.routing_evidence(self.result, scripted_spec())
        for bad in ({'provider': 'claude'}, {'ai_generated': True}, {'model': 'claude-opus-4-1'},
                    {'token_usage': {'output': 10}}):
            with self.subTest(bad):
                self.write(**bad)
                with self.assertRaises(FactoryError):
                    evidence.routing_evidence(self.result, scripted_spec())

    def test_an_ai_command_cannot_present_a_scripted_receipt(self):
        self.write()
        with self.assertRaisesRegex(FactoryError, 'does not match the scripted command'):
            evidence.routing_evidence(self.result, {'argv': ['claude', '-p'], 'model': 'm'})


class PolicyTests(unittest.TestCase):
    assessment = {'reviewed_head': 'h', 'base': 'b', 'level': 'low', 'rationale': 'small', 'covered_files': ['a.py'],
                  'requires_human': False}

    def test_a_scripted_risk_assessment_always_needs_a_person(self):
        policy = {'risk': RISK}
        ai = review_policy.assess(policy, self.assessment, ['a.py'], 'h', 'b')
        self.assertFalse(ai['requires_human'])
        self.assertNotIn('scripted_assessor', ai)
        scripted = review_policy.assess(policy, self.assessment, ['a.py'], 'h', 'b', scripted=True)
        self.assertEqual((scripted['level'], scripted['requires_human'], scripted['scripted_assessor']),
                         ('low', True, True))

    def test_check_risk_rederives_the_scripted_flag_from_routing(self):
        policy = {'risk': RISK}
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / 'risk-result.json'
            artifact.write_text(json.dumps(self.assessment), encoding='utf-8')
            def record(scripted):
                r = review_policy.assess(policy, self.assessment, ['a.py'], 'h', 'b', scripted=scripted)
                r['routing'] = {'provider': 'scripted' if scripted else 'claude'}
                r['artifact'] = {'file': str(artifact), 'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest()}
                r['digest'] = review_policy.digest(r)
                return r
            review_policy.check_risk(record(True), policy, ['a.py'], 'h', 'b')
            review_policy.check_risk(record(False), policy, ['a.py'], 'h', 'b')
            # A scripted record that drops its flag, so it no longer needs a person, is refused.
            forged = record(True)
            forged.pop('scripted_assessor')
            forged['requires_human'] = False
            forged.pop('digest')
            forged['digest'] = review_policy.digest(forged)
            with self.assertRaisesRegex(ValueError, 'policy or candidate mismatch'):
                review_policy.check_risk(forged, policy, ['a.py'], 'h', 'b')
            # Dropping the routing too is caught when the configured assessor is scripted.
            forged.pop('routing')
            forged.pop('digest')
            forged['digest'] = review_policy.digest(forged)
            review_policy.check_risk(forged, policy, ['a.py'], 'h', 'b')   # nothing left says scripted
            with self.assertRaisesRegex(ValueError, 'policy or candidate mismatch'):
                review_policy.check_risk(forged, policy, ['a.py'], 'h', 'b', scripted=True)

    def test_the_standing_approval_policy_never_signs_off_a_scripted_assessment(self):
        policy = {'author': 'Owner', 'max_level': 'medium', 'exclude_paths': [], 'note': 'routine'}
        risk = {'level': 'low', 'requires_human': True, 'assessment': {'requires_human': False},
                'scripted_assessor': True, 'routing': {'provider': 'scripted'}}
        reasons = approval_policy.decide(policy, risk, ['a.py'], {'role': 'backend'}, False, protected,
                                         review_policy.matches)
        self.assertEqual(reasons, ['the risk assessment came from a scripted fixture, not an independent assessor'])
        ai_risk = {'level': 'low', 'requires_human': True, 'assessment': {'requires_human': False}}
        self.assertEqual(approval_policy.decide(policy, ai_risk, ['a.py'], {'role': 'backend'}, False, protected,
                                                review_policy.matches),
                         [])
        self.assertEqual(approval_policy.decide(policy, ai_risk, ['a.py'], {'role': 'backend'}, False, protected,
                                                review_policy.matches, ['standards', 'spec']),
                         ['reviews came from a scripted fixture, not an AI reviewer: spec, standards'])

    def test_a_published_draft_says_which_reviews_were_scripted(self):
        review = {'lenses': {'spec': {'routing': {'provider': 'scripted'}}, 'standards': {'routing': {'provider': 'claude'}},
                             'ux': {}},
                  'risk': {'routing': {'provider': 'scripted'}}}
        self.assertEqual(scripted_notice(review), 'SCRIPTED FIXTURE, NOT AN AI MODEL: the spec review, risk assessment '
                                                  'were produced by a scripted fixture, not by an AI reviewer.\n\n')
        self.assertEqual(scripted_notice({'lenses': {'spec': {}}}), '')

    def test_command_detection(self):
        self.assertTrue(review_policy.scripted_command(scripted_spec()))
        self.assertTrue(review_policy.scripted_command({'argv': ['x', '--provider=scripted']}))
        self.assertTrue(review_policy.scripted_command({'provider': 'scripted', 'argv': []}))
        self.assertFalse(review_policy.scripted_command({'argv': ['claude', '-p'], 'provider': 'claude'}))
        self.assertFalse(review_policy.scripted_command({'argv': ['x', '--provider']}))


if __name__ == '__main__':
    unittest.main()
