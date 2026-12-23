"""Deterministic assurance fixture; never a provider/model quality evaluation."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fence import unfence  # noqa: E402

mode, prompt_path, result_path, event_dir = sys.argv[1:]
prompt = Path(prompt_path).read_text(encoding='utf-8')
ticket = json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])[0]
if mode == 'builder':
    path = Path(ticket['paths'][0]);path.parent.mkdir(parents=True, exist_ok=True)
    if 'AUTO_REPAIR' in prompt and not path.is_file():
        raise RuntimeError('Automatic repair did not start from the prior candidate')
    path.write_text('value = 42\n' + ('# corrected\n' if 'TRUSTED_REPAIR_FINDINGS' in prompt else ''), encoding='utf-8')
    result = {}
else:
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True, encoding='utf-8').strip()
    base = subprocess.check_output(['git', 'rev-parse', 'HEAD^'], text=True, encoding='utf-8').strip()
    if mode == 'risk':
        if 'COLD_TEST_EVIDENCE' in prompt or 'TRUSTED_REPAIR_FINDINGS' in prompt:
            raise RuntimeError('Contaminated independent risk prompt')
        result = {'reviewed_head': head, 'base': base, 'level': 'low', 'rationale': 'Fixture assessment',
                  'covered_files': json.loads(unfence('CHANGED_FILES', prompt)), 'requires_human': False}
        if 'RISK_STALE' in ticket['title']: result['reviewed_head'] = '0' * 40
        if 'ASK_HUMAN' in ticket['title']: result['requires_human'] = True
    else:
        evidence = json.loads(unfence('COLD_TEST_EVIDENCE', prompt))
        FINDING = ('ruff F401: unused import os' if 'LINT' in ticket['title'] else
                   'Lint passes but input is not sanitized' if 'HUMAN' in ticket['title'] else
                   'Fixture correction required')
        fail = ('REPAIR' in ticket['title'] and ('ALWAYS' in ticket['title'] or
                '# corrected' not in Path(ticket['paths'][0]).read_text(encoding='utf-8')))
        if 'SPECIALIST' in ticket['title'] and 'Review lens: security;' in prompt:
            fail, FINDING = True, 'ruff F401: unused import os'
        result = {'reviewed_head': head, 'base': base, 'verdict': 'CHANGES_REQUIRED' if fail else 'PASS',
                  'findings': [{'file': ticket['paths'][0], 'message': FINDING}] if fail else [],
                  'evidence_digest': evidence['digest'], 'tests_confirmed': True, 'covered_files': evidence['files'],
                  'acceptance_covered': list(range(len(evidence['acceptance'])))}
        result['acceptance_tests'] = [{'acceptance': i, 'tests': [{'check': evidence['checks'][0]['id'],
            'test': evidence['checks'][0]['counts']['tests'][0]['id']}]} for i in range(len(evidence['acceptance']))]
Path(result_path).write_text(json.dumps(result), encoding='utf-8')
