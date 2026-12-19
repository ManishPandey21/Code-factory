"""Five-minute walkthrough: run the two example tickets end to end in a sandbox.

No model, no credentials, no network. Builders and reviewers are the
deterministic fixture in tests/fake_agent.py, and the checks are the fixture
probe in tests/fixture_report.py. What you see is real orchestration (worktrees,
cold checks, negative controls, two review lenses, hash-chained ledger), not
real code generation: the fixture builder writes a placeholder file.

    python examples/quickstart.py            # sandbox in a new temp directory
    python examples/quickstart.py --keep     # keep the sandbox to inspect it
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / 'factory.py'


def step(title):
    print('\n=== ' + title + ' ' + '=' * max(3, 66 - len(title)), flush=True)


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True, encoding='utf-8')


def factory(repo, *args, show=True, ok=(0,)):
    p = subprocess.run([sys.executable, str(FACTORY), args[0], '--repo', str(repo), *args[1:]],
                       capture_output=True, text=True, encoding='utf-8')
    if show:
        print('$ factory.py ' + ' '.join(args))
        print((p.stdout + p.stderr).rstrip())
    if p.returncode not in ok:
        sys.exit('factory.py %s exited %d' % (args[0], p.returncode))
    return p


def configure(repo, home):
    """Point every role at the fixture agent and every check at the fixture probe."""
    events = home / 'events'
    events.mkdir()
    skill = home / 'fixture-skill.md'
    skill.write_text('Fixture: implement only the assigned files.', encoding='utf-8')
    cfg_path = repo / '.infra-factory/config.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))

    def agent(mode):
        return {'argv': [sys.executable, str(ROOT / 'tests/fake_agent.py'), mode,
                         '{prompt_file}', '{result_file}', str(events)],
                'stdin_prompt': False, 'model': 'fixture', 'primary_skill': str(skill)}
    cfg['commands'] = {role: agent('reviewer' if role == 'reviewer' else 'builder')
                       for role in ('backend', 'frontend', 'critical', 'reviewer')}
    cfg['checks'] = [[sys.executable, '-c', 'import pathlib; assert pathlib.Path("README.md").exists()']]
    kinds = {'frontend': ['unit', 'component', 'visual', 'e2e'],
             'backend': ['unit', 'api', 'integration'], 'shared': ['contract']}
    mutation = "from pathlib import Path; Path('README.md').write_text('BROKEN')"
    cfg['verification'] = {
        'path_domains': {'frontend': ['frontend'], 'backend': ['backend'], 'shared': ['shared']},
        'required': {},
        'checks': [{'id': d + '-' + k, 'domains': [d], 'kind': k,
                    'argv': [sys.executable, str(ROOT / 'tests/fixture_report.py'), '{report}', '{test_mode}'],
                    'report': d + '-' + k + '.json', 'min_tests': 1,
                    'negative_control': {'argv': [sys.executable, '-c', mutation],
                                         'expected_failures': ['fixture.readme']}}
                   for d, ks in kinds.items() for k in ks]}
    cfg['timeout_seconds'] = 60
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--keep', action='store_true', help='keep the sandbox directory afterwards')
    args = ap.parse_args()
    home = Path(tempfile.mkdtemp(prefix='factory-quickstart-'))
    repo = home / 'demo-project'
    try:
        step('1. Create a throwaway project with one commit')
        repo.mkdir()
        git(repo, 'init', '-q', '-b', 'main')
        git(repo, 'config', 'user.name', 'Quickstart')
        git(repo, 'config', 'user.email', 'quickstart@example.invalid')
        (repo / 'README.md').write_text('Quickstart sandbox\n', encoding='utf-8')
        (repo / '.gitignore').write_text('__pycache__/\n.factory-test-output/\n', encoding='utf-8')
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'Initial commit')
        print(repo)

        step('2. init + fixture configuration (committed on main)')
        factory(repo, 'init', '--apply', show=False)
        configure(repo, home)
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'Configure factory with fixture agents')
        print('Every role runs tests/fake_agent.py; every check runs tests/fixture_report.py.')

        step('3. Add the two example tickets')
        for name in ('DEMO-001', 'DEMO-002'):
            factory(repo, 'add', '--ticket', str(ROOT / 'examples' / (name + '.json')))

        step('4. Preview the batch (nothing runs yet)')
        factory(repo, 'run')

        step('5. Execute: build, cold checks, negative controls, two reviews')
        factory(repo, 'run', '--execute', '--limit', '2')

        step('6. Status')
        status = json.loads(factory(repo, 'status', show=False).stdout)
        for t in status['tickets']:
            lenses = ((t.get('review_json') or {}).get('lenses') or {})
            verdicts = ', '.join('%s=%s' % (k, v.get('verdict')) for k, v in sorted(lenses.items()))
            print('%-9s %-6s reviews: %s  verification_current=%s' % (
                t['id'], t['state'], verdicts or '-', t.get('verification_current')))
            print('          candidate worktree: %s' % (t.get('worktree') or '-'))

        step('7. Verify the hash-chained ledger')
        factory(repo, 'ledger-verify')

        step('8. Preview publication (dry run: nothing is pushed)')
        factory(repo, 'publish', '--ticket', 'DEMO-001')

        step('Done')
        ready = sum(t['state'] == 'READY' for t in status['tickets'])
        print('%d of %d tickets READY.' % (ready, len(status['tickets'])))
        print('Next: GETTING_STARTED.md wires in your real project, real agents and real checks.')
        return 0 if ready == len(status['tickets']) else 1
    finally:
        if args.keep:
            print('\nSandbox kept at ' + str(home))
        else:
            shutil.rmtree(home, ignore_errors=True)  # worktrees live beside repo, inside home


if __name__ == '__main__':
    sys.exit(main())
