"""Deterministic subprocess fixture. Never presented as an AI model run."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fence import unfence  # noqa: E402

mode, prompt_path, result_path, event_dir = sys.argv[1:5]  # bridge grants may follow
if mode == 'compactor':  # its prompt holds no ticket JSON; trailing argv picks a failure
    if 'fail' in sys.argv[5:]:
        sys.exit(1)
    summary = 'x' * 6000 if 'huge' in sys.argv[5:] else 'fixture summary'
    Path(result_path).write_text(json.dumps({'summary': summary}), encoding='utf-8')
    sys.exit(0)
prompt = Path(prompt_path).read_text(encoding='utf-8')
ticket = json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])[0]
tid = ticket['id']
events = Path(event_dir)
start = time.time()
if mode == 'planner':
    gid, objective, root = ticket['id'], ticket['objective'], ticket['paths'][0]
    marker = prompt.index('<<DATA GOAL_RECORDS ')
    records = json.JSONDecoder().raw_decode(prompt[prompt.index('{', marker):])[0]
    titles = {t['title'] for t in records['tickets']}
    proposals = []
    def planned(suffix, paths, depends_on=()):
        spec = {'ui': {'not_applicable': 'Fixture'}, 'api': {'impact': 'Fixture', 'acceptance': ['Fixture holds']},
                'data': {'not_applicable': 'Fixture'}, 'cross_cutting': {'not_applicable': 'Fixture'}}
        return {'ticket': {'id': gid + '-' + suffix, 'title': gid + ' chain step ' + suffix + ' HANDOFF', 'description': 'Fixture step',
                           'acceptance': ['Step works'], 'paths': paths, 'depends_on': list(depends_on),
                           'role': 'backend', 'goal': gid, 'spec': spec},
                'rationale': 'fixture plan', 'derived_from': []}
    if 'PROPOSE_CHAIN' in objective and not any(str(t).startswith(gid + ' chain step ') for t in titles):
        proposals += [planned('A', [root + '/step_a.py']), planned('B', [root + '/step_b.py'], [gid + '-A'])]
    if 'PROPOSE_OUTSIDE' in objective:
        proposals.append(planned('OUT', ['outside-goal/x.py']))
    done = bool(records['tickets']) and all(t['state'] == 'MERGED' for t in records['tickets'])
    complete = 'COMPLETE' in objective and done and not proposals
    result = {'goal': gid, 'proposals': proposals, 'complete': complete,
              'complete_rationale': 'All goal tickets are merged: ' + ', '.join(t['id'] for t in records['tickets']) if complete else None}
    if 'BARE_CLAIM' in objective:  # claims completion without the rationale the controller requires
        result.update(complete=True, complete_rationale=None)
    Path(result_path).write_text('this is not JSON' if 'GARBAGE' in objective else json.dumps(result), encoding='utf-8')
elif mode == 'builder':
    flag = events / ('overflow-' + tid)
    if 'OVERFLOW_ALWAYS' in ticket['title'] or ('OVERFLOW_ONCE' in ticket['title'] and not flag.exists()):
        flag.write_text('1', encoding='utf-8')  # report a context overflow the way the bridge does
        Path(result_path).with_name(Path(result_path).stem + '.overflow.json').write_text(json.dumps(
            {'schema': 1, 'provider': 'fixture', 'matched': 'prompt is too long'}), encoding='utf-8')
        sys.exit(3)
    time.sleep(.35)
    (Path.cwd()/ticket['paths'][0]).write_text('value = 42\n', encoding='utf-8')
    if 'HANDOFF' in ticket['title']:
        Path('.factory-handoff.json').write_text(json.dumps({'schema': 1, 'summary': 'fixture handoff summary',
            'interfaces': ['value: int'], 'caveats': []}), encoding='utf-8')
    if 'CONTAMINATE' in ticket['title']:
        Path('verification-ready.flag').write_text('only builder', encoding='utf-8')
    if 'EXTRA_TEST' in ticket['title']:
        Path('test_added.py').write_text('# new behaviour test, run by the trusted runner\n', encoding='utf-8')
    if 'OUTSIDE' in ticket['title']:
        Path('outside.txt').write_text('bad', encoding='utf-8')
    if '--memory-snapshot' in sys.argv and 'REMEMBER' in ticket['title']:
        # Talk to the real memory MCP server the way an agent CLI would.
        snapshot = sys.argv[sys.argv.index('--memory-snapshot') + 1]
        outbox = sys.argv[sys.argv.index('--memory-outbox') + 1]
        server = Path(__file__).resolve().parents[1] / 'memory_mcp.py'
        calls = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
                 {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                 {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                  'params': {'name': 'RecallMemory', 'arguments': {'query': 'fixture value rounding'}}},
                 {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                  'params': {'name': 'RecordMemory', 'arguments': {
                      'name': 'fixture-value', 'description': 'Fixture files hold value 42',
                      'type': 'lesson', 'body': 'Every fixture module sets value = 42.', 'paths': [ticket['paths'][0]]}}}]
        answer = subprocess.run([sys.executable, str(server), '--snapshot', snapshot, '--outbox', outbox],
                                input=''.join(json.dumps(c) + '\n' for c in calls), capture_output=True,
                                text=True, encoding='utf-8', check=True)
        (events/(tid+'-memory-tools.jsonl')).write_text(answer.stdout, encoding='utf-8')
    Path(result_path).write_text('{}', encoding='utf-8')
else:
    head = subprocess.check_output(['git','rev-parse','HEAD'], text=True, encoding='utf-8').strip()
    base = subprocess.check_output(['git','rev-parse','HEAD^'], text=True, encoding='utf-8').strip()
    if 'STALE' in ticket['title']:
        head = '0'*40
    verdict = 'CHANGES_REQUIRED' if 'REJECT' in ticket['title'] else 'PASS'
    if 'MUTATE' in ticket['title']:
        Path('reviewer-edit.txt').write_text('bad', encoding='utf-8')
    evidence = json.loads(unfence('COLD_TEST_EVIDENCE', prompt))
    result = {'verdict':verdict,'reviewed_head':head,'base':base,'findings':[], 'evidence_digest':evidence['digest'],
              'tests_confirmed':True,'covered_files':evidence['files'],'acceptance_covered':list(range(len(evidence['acceptance'])))}
    result['acceptance_tests'] = [{'acceptance': i, 'tests': [{'check': evidence['checks'][0]['id'],
        'test': evidence['checks'][0]['counts']['tests'][0]['id']}]} for i in range(len(evidence['acceptance']))]
    if 'NOTES' in ticket['title']: result['notes'] = ['nit: a zero-amount case would document the clamp']
    if 'BAD_NOTES' in ticket['title']: result['notes'] = 'not an array'
    if 'PASS_FINDINGS' in ticket['title']: result['findings'] = [{'severity': 'nit', 'summary': 'should be a note'}]
    if 'NO_EVIDENCE' in ticket['title']: result.pop('evidence_digest')
    if 'NO_FILE' in ticket['title']: result['covered_files']=[]
    if 'NO_ACCEPTANCE' in ticket['title']: result['acceptance_covered']=[]
    Path(result_path).write_text(json.dumps(result), encoding='utf-8')
end = time.time()
# the random part keeps names unique: Windows reuses pids quickly
(events/(tid+'-'+mode+'-'+str(os.getpid())+'-'+os.urandom(4).hex()+'.json')).write_text(json.dumps({'ticket':tid,'mode':mode,'start':start,'end':end,'cwd':str(Path.cwd())}), encoding='utf-8')
