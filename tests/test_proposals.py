"""Owner decisions on planner proposals: approve, reject, the cascade and who may decide."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'code_factory'   # the moved modules; the names in ROOT only forward to them
sys.path.insert(0, str(ROOT))
import agent_skills  # noqa: E402
import goals  # noqa: E402
import planner  # noqa: E402
import records  # noqa: E402
from runtime import FactoryError, locations  # noqa: E402
import test_factory  # noqa: E402
from test_planner import ticket  # noqa: E402


class ProposalDecisionTests(unittest.TestCase):
    """approve_proposal and reject_proposal against a bare ledger."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        records.initialize_db(self.home)
        with records.connect(self.home) as con:
            goals.add_goal(con, goals.validate_goal({'id': 'G', 'objective': 'Fixture', 'acceptance': ['Done'],
                                                     'paths': ['src'], 'max_tickets': 8}))

    def tearDown(self):
        self.tmp.cleanup()

    def propose(self, t, state='PROPOSED', goal='G'):
        with records.connect(self.home) as con:
            con.execute('INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,created) '
                        "VALUES(?,?,1,?,'why','[]',?,0)", (t['id'], goal, json.dumps(t), state))

    def add_ticket(self, t, state=None):
        with records.connect(self.home) as con:
            records.add_ticket(con, {}, records.validate_ticket(t))
            if state:
                con.execute('UPDATE tickets SET state=? WHERE id=?', (state, t['id']))

    def approve(self, pid):
        with records.connect(self.home) as con:
            return planner.approve_proposal(con, {}, pid, 'ann', 'ok')

    def reject(self, pid, note='no'):
        with records.connect(self.home) as con:
            return planner.reject_proposal(con, pid, 'ann', note)

    def row(self, pid):
        with records.connect(self.home) as con:
            return dict(con.execute('SELECT * FROM proposals WHERE id=?', (pid,)).fetchone())

    def events(self, pid):
        with records.connect(self.home) as con:
            return [(r['state'], json.loads(r['details'])) for r in
                    con.execute('SELECT state, details FROM events WHERE ticket_id=? ORDER BY sequence', ('proposal:' + pid,))]

    def refused(self, pid, text):
        with self.assertRaises(FactoryError) as ctx:
            self.approve(pid)
        self.assertIn(text, str(ctx.exception))
        self.assertEqual(self.row(pid)['state'], self.before)
        with records.connect(self.home) as con:
            self.assertIsNone(con.execute('SELECT 1 FROM tickets WHERE id=?', (pid,)).fetchone())

    before = 'PROPOSED'

    def test_approve_adds_pending_ticket_linked_to_goal(self):
        self.propose(ticket('G-A', ['src/a.py']))
        result = self.approve('G-A')
        self.assertEqual(result['ticket']['state'], 'PENDING')
        with records.connect(self.home) as con:
            t = con.execute("SELECT * FROM tickets WHERE id='G-A'").fetchone()
        self.assertEqual((t['state'], json.loads(t['ticket'])['goal']), ('PENDING', 'G'))
        row = self.row('G-A')
        self.assertEqual((row['state'], row['decided_by'], row['note']), ('APPROVED', 'human:ann', 'ok'))
        self.assertIsNotNone(row['decided'])
        self.assertEqual(self.events('G-A')[-1][0], 'APPROVED')
        self.assertEqual(self.events('G-A')[-1][1]['reviewer'], 'ann')

    def test_approve_in_dependency_order_only(self):
        self.propose(ticket('G-A', ['src/a.py']))
        self.propose(ticket('G-B', ['src/b.py'], depends_on=['G-A']))
        self.refused('G-B', 'G-A')
        self.approve('G-A')
        self.approve('G-B')
        self.assertEqual(self.row('G-B')['state'], 'APPROVED')
        with self.assertRaises(FactoryError):  # deciding twice is refused
            self.approve('G-B')

    def test_approve_refused_for_rejected_or_invalid_sibling(self):
        self.propose(ticket('G-R', ['src/r.py']), state='REJECTED')
        self.propose(ticket('G-I', ['src/i.py']), state='INVALID')
        self.propose(ticket('G-X', ['src/x.py'], depends_on=['G-R']))
        self.propose(ticket('G-Y', ['src/y.py'], depends_on=['G-I']))
        self.refused('G-X', 'REJECTED')
        self.refused('G-Y', 'INVALID')

    def event_count(self):
        with records.connect(self.home) as con:
            return con.execute('SELECT COUNT(*) FROM events').fetchone()[0]

    def refused_quietly(self, pid, *texts):
        events = self.event_count()
        with self.assertRaises(FactoryError) as ctx:
            self.approve(pid)
        for text in texts:
            self.assertIn(text, str(ctx.exception))
        self.assertEqual(self.row(pid)['state'], 'PROPOSED')
        self.assertEqual(self.event_count(), events)
        with records.connect(self.home) as con:
            self.assertIsNone(con.execute('SELECT 1 FROM tickets WHERE id=?', (pid,)).fetchone())

    def test_approve_rechecks_ticket_dependencies_as_they_are_now(self):
        self.add_ticket(ticket('G-1', ['src/one.py']))
        self.propose(ticket('G-A', ['src/a.py'], depends_on=['G-1']))
        with records.connect(self.home) as con:  # the dependency was rejected after the proposal
            con.execute("UPDATE tickets SET state='REJECTED' WHERE id='G-1'")
        self.refused_quietly('G-A', 'G-1', 'REJECTED')

    def test_approve_refuses_a_dependency_superseded_since_the_proposal(self):
        self.add_ticket(ticket('G-1', ['src/one.py']), state='BLOCKED')
        self.propose(ticket('G-A', ['src/a.py'], depends_on=['G-1']))
        self.add_ticket(ticket('G-2', ['src/one.py'], title='Redo one', supersedes=['G-1']))
        self.refused_quietly('G-A', 'G-1', 'REJECTED', 'Superseded by G-2')

    def test_approve_refuses_a_dependency_that_no_longer_exists(self):
        self.propose(ticket('G-A', ['src/a.py'], depends_on=['GONE']))
        self.refused_quietly('G-A', 'GONE', 'does not exist')

    def test_approve_refuses_a_foreign_dependency_that_no_longer_qualifies(self):
        for tid, path, state in (('X-1', 'src/shared.py', None), ('X-2', 'lib/other.py', None),
                                 ('X-3', 'lib/merged.py', 'MERGED')):
            t = ticket(tid, [path]); del t['goal']  # tickets outside any goal
            self.add_ticket(t, state=state)
        self.propose(ticket('G-A', ['src/a.py'], depends_on=['X-1']))
        self.propose(ticket('G-B', ['src/b.py'], depends_on=['X-2']))
        self.propose(ticket('G-C', ['src/c.py'], depends_on=['X-3']))
        self.refused_quietly('G-B', 'X-2', 'PENDING', 'outside goal G')
        self.approve('G-A')  # open and overlapping the goal paths
        self.approve('G-C')  # merged
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='BLOCKED' WHERE id='X-1'")
        self.propose(ticket('G-D', ['src/d.py'], depends_on=['X-1']))
        self.approve('G-D')  # still open
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='REJECTED' WHERE id='X-1'")
        self.propose(ticket('G-E', ['src/e.py'], depends_on=['X-1']))
        self.refused_quietly('G-E', 'X-1', 'REJECTED')

    def test_approve_keeps_open_goal_tickets_and_approved_siblings_as_dependencies(self):
        self.add_ticket(ticket('G-1', ['src/one.py']), state='BLOCKED')
        self.propose(ticket('G-A', ['src/a.py'], depends_on=['G-1']))
        self.approve('G-A')
        self.propose(ticket('G-B', ['src/b.py'], depends_on=['G-A']))
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='RUNNING' WHERE id='G-A'")
        self.approve('G-B')
        self.propose(ticket('G-C', ['src/c.py'], depends_on=['G-A']))
        with records.connect(self.home) as con:  # the approved sibling's ticket was rejected since
            con.execute("UPDATE tickets SET state='REJECTED' WHERE id='G-A'")
        self.refused_quietly('G-C', 'G-A', 'REJECTED')

    def test_reject_cascades_invalid_to_dependents(self):
        self.propose(ticket('G-A', ['src/a.py']))
        self.propose(ticket('G-B', ['src/b.py'], depends_on=['G-A']))
        self.propose(ticket('G-C', ['src/c.py'], depends_on=['G-B']))
        self.propose(ticket('G-D', ['src/d.py']))
        self.propose(ticket('G-E', ['src/e.py'], depends_on=['G-A']), state='REJECTED')
        self.assertEqual(sorted(self.reject('G-A', 'wrong approach')), ['G-B', 'G-C'])
        self.assertEqual([self.row(p)['state'] for p in ('G-A', 'G-B', 'G-C', 'G-D', 'G-E')],
                         ['REJECTED', 'INVALID', 'INVALID', 'PROPOSED', 'REJECTED'])
        self.assertEqual(self.row('G-A')['note'], 'wrong approach')
        self.assertEqual(self.row('G-A')['decided_by'], 'human:ann')
        self.assertEqual(self.row('G-B')['reason'], 'dependency rejected: G-A')
        self.assertEqual(self.row('G-C')['reason'], 'dependency rejected: G-B')
        self.assertEqual(self.events('G-C')[-1][0], 'INVALID')
        self.assertEqual(self.events('G-A')[-1][0], 'REJECTED')
        with self.assertRaises(FactoryError):
            self.reject('G-A')

    def test_decisions_require_reviewer_and_note(self):
        self.propose(ticket('G-A', ['src/a.py']))
        with records.connect(self.home) as con:
            with self.assertRaises(FactoryError):
                planner.reject_proposal(con, 'G-A', 'ann', '  ')
            with self.assertRaises(FactoryError):
                planner.approve_proposal(con, {}, 'G-A', '', 'ok')
        self.assertEqual(self.row('G-A')['state'], 'PROPOSED')

    def test_approve_refused_when_goal_closed_or_abandoned(self):
        self.propose(ticket('G-A', ['src/a.py']))
        for state in ('CLOSED', 'ABANDONED'):
            with records.connect(self.home) as con:
                con.execute('UPDATE goals SET state=? WHERE id=?', (state, 'G'))
            self.refused('G-A', state)

    def test_supersede_proposal_rejects_failed_ticket_on_approval(self):
        self.add_ticket(ticket('G-OLD', ['src/old.py']), state='BLOCKED')
        self.propose(ticket('G-NEW', ['src/old.py'], supersedes=['G-OLD']))
        self.approve('G-NEW')
        with records.connect(self.home) as con:
            old = con.execute("SELECT state FROM tickets WHERE id='G-OLD'").fetchone()
        self.assertEqual(old['state'], 'REJECTED')

    def test_supersede_refused_when_target_no_longer_blocked_or_rejected(self):
        self.add_ticket(ticket('G-OLD', ['src/old.py']), state='BLOCKED')
        self.propose(ticket('G-NEW', ['src/old.py'], supersedes=['G-OLD']))
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='MERGED' WHERE id='G-OLD'")
        self.refused('G-NEW', 'supersedes G-OLD')

    def test_invalid_stored_ticket_is_refused(self):
        self.propose({'id': 'G-BAD', 'title': 'no other fields', 'goal': 'G'})
        self.refused('G-BAD', 'invalid ticket')


class ProposalCliTests(unittest.TestCase):
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli

    def setUp(self):
        test_factory.FactoryTests.setUp(self)
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['commands']['planner'] = {'argv': [sys.executable, str(ROOT / 'tests/fake_agent.py'), 'planner', '{prompt_file}',
                                             '{result_file}', str(self.events)], 'stdin_prompt': False, 'model': 'fixture',
                                    'role_skills': {'planner': str(agent_skills.role_skill_path('planner'))}}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        g = {'id': 'G', 'objective': 'PROPOSE_CHAIN', 'acceptance': ['It works'], 'paths': ['src']}
        f = self.home / 'G-goal.json'; f.write_text(json.dumps(g), encoding='utf-8')
        self.cli('goal', 'add', '--file', str(f))

    def db(self):
        # records.connect commits and closes; Windows cannot delete a ledger that is still open.
        return records.connect(locations(self.repo)[1])

    def proposal_states(self):
        with self.db() as con:
            return {r['id']: r['state'] for r in con.execute('SELECT id, state FROM proposals')}

    def plan(self):
        self.cli('plan', '--goal', 'G', '--execute')

    def test_list_approve_reject_and_next_planner_prompt_carries_note(self):
        self.plan()
        listed = json.loads(self.cli('proposal', 'list', '--goal', 'G').stdout)['proposals']
        self.assertEqual([p['id'] for p in listed], ['G-A', 'G-B'])
        self.assertEqual(listed[1]['ticket']['depends_on'], ['G-A'])
        self.assertEqual(json.loads(self.cli('proposal', 'list', '--goal', 'NOPE').stdout), {'proposals': []})
        self.cli('proposal', 'approve', '--id', 'G-B', '--reviewer', 'ann', '--note', 'x', code=2)  # sibling pending
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', code=2)  # note required
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', '--note', 'good')
        rejected = json.loads(self.cli('proposal', 'reject', '--id', 'G-B', '--reviewer', 'ann',
                                       '--note', 'use a different module').stdout)
        self.assertEqual(rejected['invalidated'], [])
        self.assertEqual(self.proposal_states(), {'G-A': 'APPROVED', 'G-B': 'REJECTED'})
        self.assertEqual(json.loads(self.cli('status').stdout)['tickets'][0]['state'], 'PENDING')
        with self.db() as con:
            ctx = planner.planner_context(con, 'G')
        entry = [p for p in ctx['proposals'] if p['id'] == 'G-B'][0]
        self.assertEqual((entry['state'], entry['note'], entry['decided_by']),
                         ('REJECTED', 'use a different module', 'human:ann'))

    test_rejected_note_reaches_next_planner_prompt = test_list_approve_reject_and_next_planner_prompt_carries_note

    def test_list_tolerates_missing_table(self):
        with self.db() as con:
            con.execute('DROP TABLE proposals')
        self.assertEqual(json.loads(self.cli('proposal', 'list').stdout), {'proposals': []})

    def test_autopilot_and_policy_approve_cannot_approve_proposals(self):
        for name in ('autopilot.py', 'approval_policy.py', 'dispatch.py'):
            self.assertNotIn('approve_proposal', (SRC / name).read_text(encoding='utf-8'), name)
        # The one call lives in proposal_command, moved from factory.py to cli/commands.py.
        for name in ('factory.py', 'cli/publication.py', 'cli/reconcile.py', 'cli/refresh.py'):
            self.assertNotIn('approve_proposal', (SRC / name).read_text(encoding='utf-8'), name)
        source = (SRC / 'cli' / 'commands.py').read_text(encoding='utf-8')
        self.assertEqual(source.count('approve_proposal'), 1)
        head = source[:source.index('approve_proposal')]
        self.assertIn("if sub == 'approve':", head[-120:])
        self.plan()
        p = subprocess.run([sys.executable, str(ROOT / 'factory.py'), 'autopilot', '--repo', str(self.repo),
                                          '--execute', '--max-rounds', '2'], capture_output=True, text=True, encoding='utf-8')
        self.assertNotIn('Traceback', p.stderr)
        self.assertEqual(self.proposal_states(), {'G-A': 'PROPOSED', 'G-B': 'PROPOSED'})



class GoalLimitTests(unittest.TestCase):
    """One max_tickets limit for manual intake and proposal approval."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        records.initialize_db(self.home)
        with records.connect(self.home) as con:
            goals.add_goal(con, goals.validate_goal({'id': 'G', 'objective': 'Fixture', 'acceptance': ['Done'],
                                                     'paths': ['src'], 'max_tickets': 1}))

    def tearDown(self):
        self.tmp.cleanup()

    def propose(self, t):
        with records.connect(self.home) as con:
            con.execute('INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,created) '
                        "VALUES(?,?,1,?,'why','[]','PROPOSED',0)", (t['id'], t['goal'], json.dumps(t)))

    def add(self, t, **kw):
        with records.connect(self.home) as con:
            return records.add_ticket(con, {}, records.validate_ticket(t), **kw)

    def approve(self, pid):
        with records.connect(self.home) as con:
            return planner.approve_proposal(con, {}, pid, 'ann', 'ok')

    def count(self, table, where='1'):
        with records.connect(self.home) as con:
            return con.execute(f'SELECT COUNT(*) FROM {table} WHERE {where}').fetchone()[0]

    def test_manual_add_refused_when_pending_proposal_holds_last_slot(self):
        self.propose(ticket('G-P1', ['src/a.py']))
        with self.assertRaises(FactoryError) as ctx:
            self.add(ticket('G-M1', ['src/m.py']))
        self.assertIn('max_tickets 1 reached for goal G', str(ctx.exception))
        self.assertIn('--over-limit --reviewer NAME --note TEXT', str(ctx.exception))
        self.assertNotIn('raise max_tickets', str(ctx.exception))
        self.assertEqual(self.count('tickets'), 0)

    def test_approve_consumes_its_own_reservation(self):
        self.propose(ticket('G-P1', ['src/a.py']))
        self.assertEqual(self.approve('G-P1')['state'], 'APPROVED')
        self.assertEqual(self.count('tickets'), 1)

    def test_approve_refused_when_goal_full(self):
        self.add(ticket('G-M1', ['src/m.py']))
        self.propose(ticket('G-P1', ['src/a.py']))
        with self.assertRaises(FactoryError) as ctx:
            self.approve('G-P1')
        self.assertIn('max_tickets', str(ctx.exception))
        # proposal approve has no --over-limit: name what a person can do from here.
        self.assertIn('reject another pending proposal, or add the ticket by hand with '
                      '`factory.py add --over-limit --reviewer NAME --note TEXT`', str(ctx.exception))
        self.assertNotIn('raise max_tickets', str(ctx.exception))
        self.assertEqual(self.count('proposals', "state='PROPOSED'"), 1)
        self.assertEqual(self.count('tickets'), 1)

    def test_rejected_and_merged_tickets_still_count(self):
        self.add(ticket('G-M1', ['src/m.py']))
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='REJECTED'")
        with self.assertRaises(FactoryError):
            self.add(ticket('G-M2', ['src/n.py']))

    def test_over_limit_override_requires_reviewer_and_is_recorded(self):
        self.add(ticket('G-M1', ['src/m.py']))
        with self.assertRaises(FactoryError):
            self.add(ticket('G-M2', ['src/n.py']))
        self.add(ticket('G-M2', ['src/n.py']), override={'reviewer': 'ann', 'note': 'extra'})
        with records.connect(self.home) as con:
            row = con.execute("SELECT details FROM events WHERE ticket_id='G-M2' AND state='PENDING'").fetchone()
        self.assertEqual(json.loads(row['details'])['override'], {'reviewer': 'ann', 'note': 'extra'})

    def test_idempotent_replay_of_approved_proposal_is_not_refused(self):
        t = ticket('G-P1', ['src/a.py'])
        self.propose(t)
        self.approve('G-P1')
        replay = self.add(t, idempotent=True)  # the goal is full now
        self.assertTrue(replay['replayed'])
        self.assertEqual(self.count('tickets'), 1)


class GoalLimitCliTests(unittest.TestCase):
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    setUp = test_factory.FactoryTests.setUp

    def test_over_limit_flags(self):
        g = {'id': 'G', 'objective': 'x', 'acceptance': ['y'], 'paths': ['src'], 'max_tickets': 1}
        f = self.home / 'g.json'; f.write_text(json.dumps(g), encoding='utf-8')
        self.cli('goal', 'add', '--file', str(f))
        for tid in ('G-1', 'G-2'):
            tf = self.home / (tid + '.json')
            tf.write_text(json.dumps(ticket(tid, ['src/' + tid + '.py'])), encoding='utf-8')
        self.cli('add', '--ticket', str(self.home / 'G-1.json'))
        t2 = str(self.home / 'G-2.json')
        self.cli('add', '--ticket', t2, code=2)
        self.cli('add', '--ticket', t2, '--over-limit', code=2)
        self.cli('add', '--ticket', t2, '--over-limit', '--reviewer', 'ann', code=2)
        self.cli('add', '--ticket', t2, '--reviewer', 'ann', '--note', 'n', code=2)
        self.cli('add', '--ticket', t2, '--over-limit', '--reviewer', 'ann', '--note', 'extra')

    def test_over_limit_needs_a_goal_ticket(self):
        tf = self.home / 'plain.json'
        t = {k: v for k, v in ticket('P-1', ['src/p.py']).items() if k != 'goal'}
        tf.write_text(json.dumps(t), encoding='utf-8')
        p = self.cli('add', '--ticket', str(tf), '--over-limit', '--reviewer', 'ann', '--note', 'extra', code=2)
        self.assertIn('--over-limit applies only to goal tickets', p.stderr)
        self.assertEqual(json.loads(self.cli('status').stdout)['tickets'], [])


if __name__ == '__main__':
    unittest.main()
