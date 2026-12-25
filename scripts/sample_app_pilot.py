#!/usr/bin/env python3
"""Build a small app with the factory, end to end: a bill-splitting tip calculator.

Creates a throwaway application repository, configures the factory for it with a
trusted test runner, operator-owned acceptance tests and three deliberate-defect
negative controls, then drives two dependent tickets from examples/sample-app/tickets:

  TIP-001  tipcalc.core.split_bill: tip, cent rounding, validation, unit tests
  TIP-002  tipcalc.cli + python -m tipcalc: the command line (depends on TIP-001)

For each ticket: build -> cold checks -> negative controls -> two review lenses ->
READY (or AWAITING_HUMAN, which this pilot approves as the owner) -> merged into
main locally, so the next ticket can build on it. Finally it runs the finished app
from main and verifies the ledger. Nothing is pushed; publication is previewed only.

    python scripts/sample_app_pilot.py --agents scripted
        no model: a scripted builder writes a reference solution (proves the setup)
    python scripts/sample_app_pilot.py --agents claude --model claude-sonnet-5-5 \\
        --tdd-skill /path/to/superpowers/skills/test-driven-development/SKILL.md
        real builders and reviewers through a signed-in Claude Code CLI

Exit code 0 means both tickets merged and the finished app works.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

FACTORY = Path(__file__).resolve().parent.parent
SAMPLE = FACTORY / 'examples' / 'sample-app'
TRUSTED = SAMPLE / 'trusted'
TICKETS = ('TIP-001', 'TIP-002')

# One check per required backend kind; each injects a different defect into
# tipcalc/core.py and names the tests that must catch it. "repo/tests/test_core.py"
# is the builder's own test file, so builders must write tests that catch them too.
DEFECTS = {
    'unit': ('off-by-a-cent', ['test_even_split_with_tip', 'test_rounds_half_up_to_cents']),
    'api': ('no-validation', ['test_rejects_invalid_input']),
    'integration': ('ignore-tip', ['test_even_split_with_tip']),
}


def tid(classname, name):
    return json.dumps(['tipcalc', classname, name], separators=(',', ':'))


def step(title):
    print('\n=== ' + title + ' ' + '=' * max(3, 66 - len(title)), flush=True)


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True,
                          text=True, encoding='utf-8').stdout.strip()


def factory(repo, *args, show=True, ok=(0,)):
    p = subprocess.run([sys.executable, str(FACTORY / 'factory.py'), args[0], '--repo', str(repo), *args[1:]],
                       capture_output=True, text=True, encoding='utf-8')
    if show:
        print('$ factory.py ' + ' '.join(args))
        out = (p.stdout + p.stderr).rstrip()
        print(out if len(out) < 6000 else out[:3000] + '\n...\n' + out[-2500:])
    if p.returncode not in ok:
        raise SystemExit('factory.py %s exited %d' % (args[0], p.returncode))
    return p


def verification(py):
    checks = []
    for kind, (defect, acceptance) in DEFECTS.items():
        cid = 'backend-' + kind
        junit = '.factory-test-output/%s.xml' % cid
        checks.append({
            'id': cid, 'domains': ['backend'], 'kind': kind,
            'argv': [py, str(FACTORY / 'test_report.py'), '--report', '{report}', '--junit', junit,
                     '--mode', '{test_mode}', '--', py, str(TRUSTED / 'run_suite.py'), junit],
            'report': cid + '.json', 'min_tests': 1,
            'negative_control': {
                'argv': [py, str(TRUSTED / 'mutate.py'), defect, '{worktree}'],
                'expected_failures': [tid('acceptance.core', t) for t in acceptance] +
                                     [tid('repo', 'tests/test_core.py')]}})
    return {'path_domains': {'backend': ['tipcalc', 'tests'], 'frontend': ['web'], 'shared': ['shared']},
            'required': {}, 'checks': checks}


def configure(repo, home, a):
    py = sys.executable
    if a.agents == 'scripted':
        skill = home / 'scripted-skill.md'
        skill.write_text('Scripted stand-in: no model.', encoding='utf-8')
        cfg = json.loads((repo / '.infra-factory/config.json').read_text(encoding='utf-8'))
        # The scripted provider: recorded as scripted, never as an AI model, with no model or usage.
        cfg['commands'] = {role: {'argv': [py, str(FACTORY / 'agent_bridge.py'), '--provider', 'scripted',
                                           '--mode', 'reviewer' if role == 'reviewer' else 'builder',
                                           '--script', str(SAMPLE / 'scripted_agent.py'),
                                           '--prompt-file', '{prompt_file}', '--result-file', '{result_file}'],
                                  'stdin_prompt': False, 'provider': 'scripted', 'primary_skill': str(skill)}
                           for role in ('backend', 'frontend', 'critical', 'reviewer')}
        cfg['scripted_reviews'] = True   # a demo: its reviews are labelled scripted, not AI reviews
        cfg['timeout_seconds'] = 300
    else:
        argv = [py, str(FACTORY / 'configure.py'), '--repo', str(repo), '--tdd-skill', a.tdd_skill,
                '--provider', a.agents, '--model', a.model, '--effort', a.effort,
                '--builder-command', 'python3 -m unittest', '--builder-command', 'python -m unittest', '--apply']
        subprocess.run(argv, check=True, capture_output=True, text=True)
        for backup in (repo / '.infra-factory').glob('*.bak*'):
            backup.unlink()
        cfg = json.loads((repo / '.infra-factory/config.json').read_text(encoding='utf-8'))
        cfg['timeout_seconds'] = a.timeout
    cfg['checks'] = [[py, str(TRUSTED / 'run_suite.py'), '--compile']]
    cfg['verification'] = verification(py)
    (repo / '.infra-factory/config.json').write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')


def ticket_row(repo, ticket):
    status = json.loads(factory(repo, 'status', show=False).stdout)
    return next(t for t in status['tickets'] if t['id'] == ticket)


def summarize(row):
    lenses = ((row.get('review_json') or {}).get('lenses') or {})
    verdicts = ', '.join('%s=%s' % (k, v.get('verdict')) for k, v in sorted(lenses.items()))
    print('%s: %s  reviews: %s  head: %s' % (row['id'], row['state'], verdicts or '-',
                                            (row.get('head_sha') or '-')[:12]))
    scripted = sorted(k for k, v in lenses.items() if (v.get('routing') or {}).get('provider') == 'scripted')
    if scripted:
        print('  reviewed by a scripted fixture, not an AI model: ' + ', '.join(scripted))
    if row.get('error'):
        print('  error: ' + str(row['error'])[:1500])


def drive(repo, ticket):
    """Run one ticket to a merged candidate on main. Returns True on success."""
    step('Build, verify and review ' + ticket)
    started = time.monotonic()
    factory(repo, 'run', '--execute', '--limit', '1', ok=(0, 1))
    row = ticket_row(repo, ticket)
    summarize(row)
    print('took %.0fs' % (time.monotonic() - started))
    if row['state'] == 'AWAITING_HUMAN':
        risk = (row.get('review_json') or {}).get('risk') or {}
        step('Approve ' + ticket + ' as the owner (pre-approved for this pilot)')
        factory(repo, 'approve', '--ticket', ticket, '--head', row['head_sha'],
                '--risk-digest', risk.get('digest', ''), '--reviewer', 'owner',
                '--note', 'Sample-app pilot: the owner pre-approved every human gate.')
        row = ticket_row(repo, ticket)
        summarize(row)
    if row['state'] != 'READY':
        return False
    step('Merge ' + ticket + ' into main (the owner merges; the factory never does)')
    factory(repo, 'publish', '--ticket', ticket)  # dry run: shows what would be pushed
    git(repo, 'merge', '--no-ff', '-q', '-m', 'Merge %s candidate' % ticket, row['head_sha'])
    print(git(repo, 'log', '--oneline', '-3'))
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                epilog=__doc__.split('\n\n', 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--agents', choices=['scripted', 'claude', 'codex'], default='scripted')
    p.add_argument('--model', help='model ID for every role (required with real agents)')
    p.add_argument('--effort', default='low')
    p.add_argument('--tdd-skill', help='Superpowers test-driven-development/SKILL.md (required with real agents)')
    p.add_argument('--timeout', type=int, default=1800, help='seconds per agent run with real agents')
    p.add_argument('--keep', action='store_true', help='keep the sandbox even when the pilot passes')
    a = p.parse_args()
    if a.agents != 'scripted' and not (a.model and a.tdd_skill):
        p.error('--model and --tdd-skill are required with real agents')
    if sys.version_info < (3, 10):
        p.error('the factory needs Python 3.10 or newer; this is ' + sys.version.split()[0])

    home = Path(tempfile.mkdtemp(prefix='sample-app-pilot-')).resolve()
    repo = home / 'tipcalc-app'
    passed = False
    try:
        step('1. Create the application repository')
        repo.mkdir()
        git(repo, 'init', '-q', '-b', 'main')
        git(repo, 'config', 'user.name', 'Sample App Pilot')
        git(repo, 'config', 'user.email', 'pilot@example.invalid')
        (repo / 'README.md').write_text('# tipcalc\n\nSplit a bill and its tip evenly: '
                                        '`python -m tipcalc TOTAL TIP_PERCENT PEOPLE`.\n'
                                        'Built ticket by ticket by Infra Code Factory.\n', encoding='utf-8')
        (repo / '.gitignore').write_text('__pycache__/\n.factory-test-output/\n', encoding='utf-8')
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'Initial commit')
        print(repo)

        step('2. Configure the factory (%s agents) and commit the configuration' % a.agents)
        factory(repo, 'init', '--apply', show=False)
        configure(repo, home, a)
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'Configure Infra Code Factory')
        cfg = json.loads((repo / '.infra-factory/config.json').read_text(encoding='utf-8'))
        for check in cfg['verification']['checks']:
            print('%-20s defect: %-14s must fail: %s' % (check['id'], check['negative_control']['argv'][2],
                                                         ', '.join(json.loads(t)[2] for t in
                                                                   check['negative_control']['expected_failures'])))

        step('3. Add the tickets')
        for name in TICKETS:
            factory(repo, 'add', '--ticket', str(SAMPLE / 'tickets' / (name + '.json')))
        factory(repo, 'run')  # preview: TIP-002 waits for TIP-001

        for name in TICKETS:
            if not drive(repo, name):
                print('\n%s did not reach READY; see the error above and %s' % (name, repo))
                return 1

        step('4. Run the finished app from main')
        env_py = [sys.executable]
        app = subprocess.run(env_py + ['-m', 'tipcalc', '100', '15', '4'], cwd=repo,
                             capture_output=True, text=True)
        print('$ python -m tipcalc 100 15 4\n' + (app.stdout + app.stderr).strip())
        bad = subprocess.run(env_py + ['-m', 'tipcalc', '100', '15', '0'], cwd=repo,
                             capture_output=True, text=True)
        print('$ python -m tipcalc 100 15 0   (exit %d)\n%s' % (bad.returncode, bad.stderr.strip()))
        tests = subprocess.run(env_py + ['-m', 'unittest', 'discover', '-s', 'tests', '-v'], cwd=repo,
                               capture_output=True, text=True)
        print('$ python -m unittest discover -s tests\n' + tests.stderr.strip()[-1500:])
        print(git(repo, 'log', '--oneline', '--graph', '-8'))

        step('5. Verify the hash-chained ledger')
        ledger = factory(repo, 'ledger-verify', show=False)
        print('ledger ok:', json.loads(ledger.stdout).get('ok'))

        passed = (app.returncode == 0 and app.stdout.strip() == 'Each person pays 28.75' and
                  bad.returncode == 2 and tests.returncode == 0 and json.loads(ledger.stdout).get('ok'))
        print('\nPILOT ' + ('PASSED' if passed else 'FAILED'))
        return 0 if passed else 1
    finally:
        if passed and not a.keep:
            shutil.rmtree(home, ignore_errors=True)
        else:
            print('Sandbox kept at ' + str(home))


if __name__ == '__main__':
    sys.exit(main())
