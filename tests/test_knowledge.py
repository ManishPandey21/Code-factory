"""Asset and exploration records: what each ticket produced and what each attempt ended as."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import knowledge  # noqa: E402
import records  # noqa: E402
from runtime import locations  # noqa: E402
import test_factory  # noqa: E402
import test_negative_control  # noqa: E402


def ledger(home):
    # records.connect commits and closes; Windows cannot delete a ledger that is still open.
    return records.connect(home)


class KnowledgeIntegration(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure_probe = test_negative_control.NegativeControlTests.configure_probe

    def rows(self, table, tid):
        with ledger(locations(self.repo)[1]) as con:
            return [dict(r) for r in con.execute(f'SELECT * FROM {table} WHERE ticket_id=? ORDER BY id', (tid,))]

    def test_ready_ticket_records_files_tests_symbols_interfaces(self):
        self.add('A', paths=['A.py'], title='Implement HANDOFF fixture')
        self.cli('run', '--execute')
        row = self.states()['A']
        self.assertEqual(row['state'], 'READY', row['error'])
        assets = self.rows('assets', 'A')
        self.assertEqual([(a['kind'], a['name'], a['path'], a['source']) for a in assets],
                         [('file', 'A.py', 'A.py', 'controller'), ('interface', 'value: int', None, 'builder')])
        self.assertTrue(all(a['status'] == 'candidate' and a['head_sha'] == row['head_sha'] for a in assets))
        self.assertEqual(len(assets[0]['evidence_sha256']), 64)
        with ledger(locations(self.repo)[1]) as con:
            details = [json.loads(r['details']) for r in con.execute("SELECT details FROM events WHERE ticket_id='A'")]
        self.assertIn({'action': 'assets', 'count': 2}, details)

        # Tests come from passing report entries of added files; symbols are top-level defs and
        # classes of changed Python files (unparsable files are skipped).
        base = self.git('rev-parse', 'HEAD')
        (self.repo / 'lib.py').write_text('import os\n\ndef f():\n    def inner(): pass\n\nasync def g(): pass\n\nclass K:\n    def m(self): pass\n', encoding='utf-8')
        (self.repo / 'broken.py').write_text('def (:\n', encoding='utf-8')
        (self.repo / 'test_lib.py').write_text('def test_f(): pass\n', encoding='utf-8')
        (self.repo / 'README.md').write_text('changed\n', encoding='utf-8')
        self.commit()
        head = self.git('rev-parse', 'HEAD')
        report = self.home / 'report.json'
        report.write_text(json.dumps({'status': 'passed', 'total': 2, 'passed': 2, 'failed': 0, 'skipped': 0, 'tests': [
            {'id': 'test_lib.py::test_f', 'status': 'passed'}, {'id': 'test_old.py::test_x', 'status': 'passed'}]}),
            encoding='utf-8')
        review = {'verdict': 'PASS', 'lenses': {'spec': {'evidence': {'checks': [{'report': str(report)}]}}}}
        home = locations(self.repo)[1]
        with records.connect(home) as con:
            con.execute("INSERT INTO tickets(id,ticket,state,updated) VALUES('S','{}','READY',0)")
            n = knowledge.record_assets(con, self.repo, {'id': 'S', 'ticket': json.dumps({'id': 'S', 'goal': 'G1'}),
                                                         'base_sha': base, 'head_sha': head, 'review_json': json.dumps(review),
                                                         'handoff_json': None, 'state': 'READY'})
        rows = self.rows('assets', 'S')
        self.assertEqual(n, len(rows))
        self.assertTrue(all(a['goal_id'] == 'G1' and a['source'] == 'controller' for a in rows))
        kinds = lambda kind: [(a['name'], a['path']) for a in rows if a['kind'] == kind]  # noqa: E731
        self.assertEqual(sorted(kinds('file')), [(p, p) for p in ('README.md', 'broken.py', 'lib.py', 'test_lib.py')])
        self.assertEqual(kinds('test'), [('test_lib.py::test_f', 'test_lib.py')])
        self.assertEqual(sorted(kinds('symbol')), [('K', 'lib.py'), ('f', 'lib.py'), ('g', 'lib.py'), ('test_f', 'test_lib.py')])
        import hashlib
        [test] = [a for a in rows if a['kind'] == 'test']
        self.assertEqual(test['evidence_sha256'], hashlib.sha256(report.read_bytes()).hexdigest())
        # The exact bytes git prints: text mode would turn Windows CRLF into LF and change the hash.
        raw = subprocess.check_output(['git', '-C', str(self.repo), 'diff', '--no-renames', base, head])
        diff_sha = hashlib.sha256(raw.strip()).hexdigest()
        self.assertTrue(all(a['evidence_sha256'] == diff_sha for a in rows if a['kind'] in ('file', 'symbol')))

    def test_assets_failure_keeps_ticket_state(self):
        self.add('A')
        # A failing extractor must not change the outcome: an unknown base makes git diff fail.
        import dispatch
        home = locations(self.repo)[1]
        with records.connect(home) as con:
            con.execute("UPDATE tickets SET state='READY', base_sha='0000000', head_sha='1111111' WHERE id='A'")
        dispatch.record_ticket_assets(self.repo, home, 'A', 'READY')
        self.assertEqual(self.states()['A']['state'], 'READY')
        with ledger(home) as con:
            last = json.loads(con.execute('SELECT details FROM events ORDER BY sequence DESC LIMIT 1').fetchone()[0])
        self.assertEqual(last['action'], 'assets_failed')
        self.assertFalse(self.rows('assets', 'A'))

    def test_blocked_review_records_exploration_with_verdict_and_fingerprint(self):
        self.add('A', title='REJECT fixture')
        self.cli('run', '--execute', code=1)
        row = self.states()['A']
        self.assertEqual(row['state'], 'BLOCKED')
        [x] = self.rows('exploration', 'A')
        self.assertEqual((x['outcome'], x['verdict'], x['attempt'], x['head_sha']),
                         ('BLOCKED', 'CHANGES_REQUIRED', 1, row['head_sha']))
        self.assertEqual(x['fingerprint'], knowledge.fingerprint(row['error']))
        self.assertEqual(x['summary'], row['error'][:300])
        self.assertIsNone(x['goal_id'])

    def test_merge_unmerge_reject_update_asset_status(self):
        self.add('A')
        self.cli('run', '--execute')
        head = self.states()['A']['head_sha']
        status = lambda tid: {a['status'] for a in self.rows('assets', tid)}  # noqa: E731
        self.assertEqual(status('A'), {'candidate'})
        before = self.git('rev-parse', 'HEAD')
        self.git('merge', '--ff-only', head)
        self.cli('run', '--execute')
        self.assertEqual(self.states()['A']['state'], 'MERGED')
        self.assertEqual(status('A'), {'merged'})
        self.git('reset', '-q', '--hard', before)
        self.cli('run', '--execute')
        self.assertEqual(self.states()['A']['state'], 'READY')
        self.assertEqual(status('A'), {'candidate'})
        self.cli('reject', '--ticket', 'A', '--expect-head', self.states()['A']['head_sha'], '--reason', 'not wanted')
        self.assertEqual(status('A'), {'withdrawn'})
        outcomes = [x['outcome'] for x in self.rows('exploration', 'A')]
        self.assertEqual(outcomes[0], 'READY')
        self.assertEqual(outcomes[-1], 'REJECTED')

    def test_asset_status_follows_the_merged_head(self):
        """READY at h1, a new attempt ends BLOCKED at h2, then the owner merges h2 by hand."""
        self.add('A')
        self.cli('run', '--execute')
        h1 = self.states()['A']['head_sha']
        home = locations(self.repo)[1]
        with records.connect(home) as con:  # the next attempt's reviewer asks for changes
            t = json.loads(con.execute("SELECT ticket FROM tickets WHERE id='A'").fetchone()[0])
            con.execute("UPDATE tickets SET state='PENDING', ticket=? WHERE id='A'",
                        (json.dumps(dict(t, title='REJECT fixture')),))
        self.cli('run', '--execute', code=1)
        row = self.states()['A']
        h2 = row['head_sha']
        self.assertEqual(row['state'], 'BLOCKED')
        self.assertNotEqual(h1, h2)
        by_head = lambda: {(a['head_sha'], a['status']) for a in self.rows('assets', 'A')}  # noqa: E731
        # The new attempt withdrew h1's rows: the planner no longer sees them as a candidate.
        self.assertEqual(by_head(), {(h1, 'withdrawn')})
        self.git('merge', '--ff-only', '-q', h2)
        self.cli('run', '--execute')
        self.assertEqual(self.states()['A']['state'], 'MERGED')
        # h2's assets were recorded on the merge and marked merged; h1's stay withdrawn.
        self.assertEqual(by_head(), {(h1, 'withdrawn'), (h2, 'merged')})
        with ledger(home) as con:
            details = [json.loads(r['details']) for r in con.execute("SELECT details FROM events WHERE ticket_id='A'")]
        moves = [(d['status'], d.get('head')) for d in details if d.get('action') == 'assets_status']
        self.assertEqual(moves, [('withdrawn', None), ('merged', h2)])
        self.cli('ledger-verify')

    def test_merge_with_unrecordable_head_logs_failure_and_keeps_merge(self):
        self.add('A')
        home = locations(self.repo)[1]
        with records.connect(home) as con:
            con.execute("UPDATE tickets SET state='MERGED', base_sha='0000000', head_sha='1111111' WHERE id='A'")
            row = dict(con.execute("SELECT * FROM tickets WHERE id='A'").fetchone())
            self.assertEqual(knowledge.assets_merged(con, self.repo, row), 0)
        self.assertEqual(self.states()['A']['state'], 'MERGED')
        self.assertFalse(self.rows('assets', 'A'))
        with ledger(home) as con:
            last = json.loads(con.execute('SELECT details FROM events ORDER BY sequence DESC LIMIT 1').fetchone()[0])
        self.assertEqual(last['action'], 'assets_failed')
        self.cli('ledger-verify')

    def test_new_candidate_withdraws_earlier_head_with_event(self):
        self.add('A')
        home = locations(self.repo)[1]
        base = self.git('rev-parse', 'HEAD')
        (self.repo / 'A.py').write_text('value = 1\n', encoding='utf-8')
        self.commit()
        head = self.git('rev-parse', 'HEAD')
        row = {'id': 'A', 'ticket': '{}', 'base_sha': base, 'head_sha': head, 'review_json': None, 'handoff_json': None}
        with records.connect(home) as con:
            con.execute("INSERT INTO assets(ticket_id,head_sha,kind,name,source,status,at) "
                        "VALUES('A','old','file','A.py','controller','candidate',0)")
            knowledge.record_assets(con, self.repo, row)
        self.assertEqual({(a['head_sha'], a['status']) for a in self.rows('assets', 'A')},
                         {('old', 'withdrawn'), (head, 'candidate')})
        with ledger(home) as con:
            details = [json.loads(r['details']) for r in con.execute("SELECT details FROM events WHERE ticket_id='A'")]
        self.assertIn({'action': 'assets_status', 'status': 'withdrawn', 'count': 1, 'reason': 'new candidate'}, details)

    def test_superseded_ticket_assets_withdrawn_and_exploration_recorded(self):
        self.add('A', title='REJECT fixture')
        self.cli('run', '--execute', code=1)
        home = locations(self.repo)[1]
        with records.connect(home) as con:  # give the blocked ticket a candidate asset to withdraw
            con.execute("INSERT INTO assets(ticket_id,head_sha,kind,name,source,status,at) "
                        "VALUES('A','h','file','A.py','controller','candidate',0)")
        t = {'id': 'A2', 'title': 'Replace', 'description': 'd', 'acceptance': ['x'], 'paths': ['A.py'],
             'depends_on': [], 'role': 'backend', 'supersedes': ['A'],
             'spec': {k: {'impact': 'i', 'acceptance': ['a']} for k in ('ui', 'api', 'data', 'cross_cutting')}}
        f = self.home / 'A2.json'
        f.write_text(json.dumps(t), encoding='utf-8')
        self.cli('add', '--ticket', str(f))
        self.assertEqual({a['status'] for a in self.rows('assets', 'A')}, {'withdrawn'})
        self.assertEqual([x['outcome'] for x in self.rows('exploration', 'A')], ['BLOCKED', 'REJECTED'])
        self.cli('ledger-verify')


class KnowledgeUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        records.initialize_db(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def ticket(self, tid, paths, goal=None, state='PENDING'):
        t = {'id': tid, 'paths': paths}
        if goal:
            t['goal'] = goal
        with records.connect(self.home) as con:
            con.execute('INSERT INTO tickets(id,ticket,state,updated) VALUES(?,?,?,0)', (tid, json.dumps(t), state))
        return t

    def test_same_error_same_fingerprint(self):
        self.ticket('A', ['a.py'])
        self.ticket('B', ['b.py'])
        records.update(self.home, 'A', 'BLOCKED', error='FactoryError: check failed in /tmp/x/1234 at abcdef1234')
        records.update(self.home, 'B', 'BLOCKED', error='FactoryError: check failed in /var/y/9 at 0123456789ab')
        records.update(self.home, 'B', 'BLOCKED', error='FactoryError: a different failure')
        with ledger(self.home) as con:
            fps = [r['fingerprint'] for r in con.execute('SELECT fingerprint FROM exploration ORDER BY id')]
        self.assertEqual(fps[0], fps[1])
        self.assertNotEqual(fps[0], fps[2])
        import autopilot
        self.assertIs(autopilot.fingerprint, knowledge.fingerprint)
        # Review findings are the input when present; else the error; else the outcome.
        self.ticket('C', ['c.py'], state='REVIEWING')  # reviews finish from REVIEWING (ticket_states)
        review = {'verdict': 'CHANGES_REQUIRED', 'lenses': {
            'spec': {'verdict': 'CHANGES_REQUIRED', 'findings': [{'summary': 'missing test'}, 'plain finding']}}}
        records.update(self.home, 'C', 'AWAITING_HUMAN', review_json=json.dumps(review))
        records.update(self.home, 'C', 'READY')
        with ledger(self.home) as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM exploration WHERE ticket_id='C' ORDER BY id")]
        self.assertEqual(rows[0]['fingerprint'], knowledge.fingerprint(json.dumps(autopilot.review_findings({'review_json': review}), sort_keys=True)))
        self.assertEqual(rows[0]['summary'], 'missing test\nplain finding')
        self.assertEqual(rows[0]['verdict'], 'CHANGES_REQUIRED')
        # Non-outcome states write nothing.
        records.update(self.home, 'C', 'READY', pr_url='https://example.invalid/pr/1')  # same outcome again: no row
        records.update(self.home, 'C', 'RUNNING', review_json=None, attempts=1)
        records.update(self.home, 'C', 'REVIEWING')
        records.update(self.home, 'C', 'READY')
        with ledger(self.home) as con:
            outcomes = [(r[0], r[1]) for r in con.execute("SELECT outcome, attempt FROM exploration WHERE ticket_id='C' ORDER BY id")]
        self.assertEqual(outcomes, [('AWAITING_HUMAN', 0), ('READY', 0), ('READY', 1)])
        self.assertEqual(knowledge.fingerprint(None), knowledge.fingerprint(''))

    def test_review_findings_fingerprint_before_error(self):
        import autopilot

        def review(*findings, other=None):
            lenses = {'spec': {'verdict': 'CHANGES_REQUIRED', 'findings': list(findings)},
                      'standards': {'verdict': 'PASS', 'findings': []}}
            if other:
                lenses['risk'] = {'verdict': 'INCONCLUSIVE', 'findings': [other]}
            return {'verdict': 'CHANGES_REQUIRED', 'lenses': lenses}

        def block(tid, rv, attempts, error='Review verdict: CHANGES_REQUIRED'):
            records.update(self.home, tid, 'RUNNING', attempts=attempts, review_json=None, error=None)
            records.update(self.home, tid, 'BLOCKED', review_json=json.dumps(rv) if rv else None, error=error)

        def latest(tid):
            with ledger(self.home) as con:
                return dict(con.execute('SELECT * FROM exploration WHERE ticket_id=? ORDER BY id DESC LIMIT 1', (tid,)).fetchone())

        for tid in ('A', 'B', 'C'):
            self.ticket(tid, [tid + '.py'])
        first = review({'summary': 'missing negative test'}, other='flaky check')
        block('A', first, 1)
        block('B', review({'summary': 'wrong rounding'}), 1)
        a, b = latest('A'), latest('B')
        self.assertNotEqual(a['fingerprint'], b['fingerprint'])
        self.assertEqual((a['summary'], a['verdict']), ('missing negative test', 'CHANGES_REQUIRED'))
        self.assertEqual(a['fingerprint'], autopilot.fingerprint(json.dumps(autopilot.review_findings({'review_json': first}), sort_keys=True)))
        block('A', review({'summary': 'missing negative test'}, other='flaky check'), 2)  # retry, same findings
        retry = latest('A')
        self.assertEqual(retry['attempt'], 2)
        self.assertEqual(retry['fingerprint'], a['fingerprint'])
        # Findings of a non-CHANGES_REQUIRED lens count when no lens requires changes.
        block('B', {'verdict': 'INCONCLUSIVE', 'lenses': {'risk': {'verdict': 'INCONCLUSIVE', 'findings': ['no coverage']}}}, 2)
        self.assertEqual(latest('B')['summary'], 'no coverage')
        # A failure with no review findings fingerprints the error.
        block('C', None, 1, error='FactoryError: check backend-unit failed in /tmp/run/7')
        c = latest('C')
        self.assertEqual(c['fingerprint'], knowledge.fingerprint('FactoryError: check backend-unit failed in /tmp/run/7'))
        self.assertIsNone(c['verdict'])

    def test_exploration_written_in_same_transaction_as_state(self):
        self.ticket('A', ['a.py'])
        records.update(self.home, 'A', 'BLOCKED', error='boom')
        with ledger(self.home) as con:
            [x] = [dict(r) for r in con.execute('SELECT * FROM exploration')]
            events = [dict(r) for r in con.execute('SELECT * FROM events ORDER BY sequence')]
        state_event, exploration_event = events[-2], events[-1]
        self.assertEqual((state_event['state'], json.loads(state_event['details'])), ('BLOCKED', {'error': 'boom'}))
        self.assertEqual(exploration_event['sequence'], state_event['sequence'] + 1)
        self.assertEqual(json.loads(exploration_event['details']), {'action': 'exploration', 'id': x['id'], 'outcome': 'BLOCKED'})
        with patch('knowledge.record_exploration', side_effect=RuntimeError('disk')):
            with self.assertRaises(RuntimeError):
                records.update(self.home, 'A', 'REJECTED', error='later')
        with ledger(self.home) as con:
            self.assertEqual(con.execute("SELECT state FROM tickets WHERE id='A'").fetchone()[0], 'BLOCKED')
            self.assertEqual(con.execute('SELECT COUNT(*) FROM events').fetchone()[0], len(events))
            self.assertEqual(con.execute('SELECT COUNT(*) FROM exploration').fetchone()[0], 1)

    def test_failed_approaches_scoped_by_goal_or_path_overlap(self):
        mine = self.ticket('T', ['pkg/mod.py'])
        goal_ticket = self.ticket('G', ['other/x.py'], goal='G1')
        self.ticket('SAMEGOAL', ['far/away.py'], goal='G1')
        self.ticket('PARENT', ['pkg'])
        self.ticket('CHILD', ['pkg/mod.py/inner'])
        self.ticket('ELSEWHERE', ['pkgx/mod.py'])
        for tid in ('SAMEGOAL', 'PARENT', 'CHILD', 'ELSEWHERE', 'T'):
            records.update(self.home, tid, 'BLOCKED', error='failed ' + tid)
        records.update(self.home, 'PARENT', 'RUNNING')  # a later attempt succeeds:
        records.update(self.home, 'PARENT', 'REVIEWING')
        records.update(self.home, 'PARENT', 'READY')  # successes are not failed approaches
        records.update(self.home, 'PARENT', 'REJECTED', error='rejected PARENT')
        with records.connect(self.home) as con:
            by_path = knowledge.failed_approaches(con, mine)
            by_goal = knowledge.failed_approaches(con, goal_ticket)
            limited = knowledge.failed_approaches(con, mine, limit=2)
        self.assertEqual([(r['ticket_id'], r['outcome']) for r in by_path],
                         [('PARENT', 'REJECTED'), ('T', 'BLOCKED'), ('CHILD', 'BLOCKED'), ('PARENT', 'BLOCKED')])
        self.assertEqual(set(by_path[0]), {'id', 'ticket_id', 'attempt', 'outcome', 'verdict', 'fingerprint', 'summary'})
        self.assertEqual([r['ticket_id'] for r in by_goal], ['SAMEGOAL'])
        self.assertEqual(len(limited), 2)


class Portability(unittest.TestCase):
    def test_knowledge_imports_without_records_or_autopilot(self):
        code = 'import sys, knowledge; assert "records" not in sys.modules and "autopilot" not in sys.modules'
        subprocess.run([sys.executable, '-c', code], cwd=ROOT, check=True)


if __name__ == '__main__':
    unittest.main()
