"""Autopilot wakes the planner for eligible goals; proposals and goal decisions wait in the inbox."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import control_plane_api  # noqa: E402
import goals  # noqa: E402
import records  # noqa: E402
from runtime import locations  # noqa: E402
import test_factory  # noqa: E402
import test_planner  # noqa: E402
from test_planner import ticket  # noqa: E402


class AutopilotPlannerTests(unittest.TestCase):
    setUp_planner = test_planner.PlannerRunTests.setUp
    setUp_factory = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    add_goal = test_planner.PlannerRunTests.add_goal
    add_ticket = test_planner.PlannerRunTests.add_ticket
    db = test_planner.PlannerRunTests.db
    proposals = test_planner.PlannerRunTests.proposals
    goal_row = test_planner.PlannerRunTests.goal_row

    def setUp(self):
        self.setUp_planner()
        # Goal paths live under src/; the fake builder writes into it.
        (self.repo / 'src').mkdir()
        (self.repo / 'src' / 'README.md').write_text('Goal work\n', encoding='utf-8')
        self.commit()
        self.home_dir = locations(self.repo)[1]

    def pilot(self, *args, code=0):
        p = self.cli('autopilot', *args, code=code)
        events = [json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(events[-1]['event'], 'stop')
        return events

    @staticmethod
    def plan_steps(events):
        return [e for e in events if e.get('event') == 'step' and e.get('action') == 'plan']

    def needs(self, items):
        return {i['subject' if 'subject' in i else 'ticket']: i['need'] for i in items}

    def test_autopilot_runs_planner_once_on_change_then_waits_for_owner(self):
        self.add_goal()
        events = self.pilot('--execute')
        [step] = self.plan_steps(events)
        self.assertEqual((step['ticket'], step['returncode']), ('goal:G', 0))
        self.assertEqual(self.goal_row()['planner_runs'], 1)
        self.assertEqual({p['state'] for p in self.proposals().values()}, {'PROPOSED'})
        # Autopilot never approves: no ticket exists, and a second pass does not wake the planner.
        self.assertEqual(self.states(), {})
        events = self.pilot('--execute')
        self.assertEqual(self.plan_steps(events), [])
        self.assertEqual(self.goal_row()['planner_runs'], 1)
        self.assertEqual(self.states(), {})

    def test_autopilot_stops_quiescent_with_plan_approval_in_inbox(self):
        self.add_goal()
        stop = self.pilot('--execute')[-1]
        self.assertTrue(stop['reason'].startswith('quiescent'), stop)
        self.assertEqual(self.needs(stop['inbox']), {'proposal:G-A': 'approve plan', 'proposal:G-B': 'approve plan'})
        item = next(i for i in stop['inbox'] if i['subject'] == 'proposal:G-A')
        self.assertEqual(item['ticket'], 'proposal:G-A')
        self.assertEqual(item['goal'], 'G')
        self.assertEqual(item['command'], 'factory.py proposal approve --id G-A --reviewer "NAME" --note "..."')
        listed = json.loads(self.cli('inbox').stdout)['inbox']
        self.assertEqual(self.needs(listed), self.needs(stop['inbox']))

    def test_planner_counts_against_step_budget(self):
        self.add('A')
        self.add_goal()
        stop = self.pilot('--execute', '--max-steps', '1', code=3)[-1]
        self.assertIn('agent-step budget used (1/1)', stop['reason'])
        self.assertEqual(stop['agent_steps'], 1)
        self.assertEqual(self.states()['A']['state'], 'READY')
        self.assertEqual(self.goal_row()['planner_runs'], 0)
        # With room for one more step, the planner runs and is counted.
        stop = self.pilot('--execute', '--max-steps', '1')[-1]
        self.assertEqual((stop['agent_steps'], self.goal_row()['planner_runs']), (1, 1))

    def test_queue_lists_plan_approval_and_goal_confirmation(self):
        self.add_goal('G')
        self.add_goal('DONE', objective='COMPLETE', paths=['done'])
        self.add_ticket(ticket('DONE-1', ['done/a.py'], goal='DONE'))
        with self.db() as con:
            con.execute("UPDATE tickets SET state='MERGED' WHERE id='DONE-1'")
        self.add_goal('BAD', objective='GARBAGE', paths=['bad'])
        events = self.pilot('--execute')
        self.assertEqual(sorted(s['ticket'] for s in self.plan_steps(events)), ['goal:BAD', 'goal:DONE', 'goal:G'])
        self.assertEqual(self.goal_row('DONE')['state'], 'COMPLETE_PROPOSED')
        items = control_plane_api.queue(self.home_dir, self.repo)['items']
        by_subject = {i['subject']: i for i in items if 'subject' in i}
        self.assertEqual(set(by_subject), {'proposal:G-A', 'proposal:G-B', 'goal:DONE', 'goal:BAD'})
        approve = by_subject['proposal:G-A']
        self.assertEqual((approve['category'], approve['priority'], approve['title']),
                         ('Plan approval', 'high', 'G chain step A HANDOFF'))
        confirm = by_subject['goal:DONE']
        self.assertEqual((confirm['need'], confirm['category'], confirm['priority']),
                         ('confirm goal complete', 'Confirm goal complete', 'normal'))
        self.assertIn('factory.py goal close --goal DONE --reviewer "NAME" --note "..."', confirm['command'])
        self.assertIn('All goal tickets are merged', confirm['detail'])
        failed = by_subject['goal:BAD']
        self.assertEqual((failed['need'], failed['category'], failed['priority']),
                         ('planner failed', 'Planner failure', 'high'))
        self.assertIn('JSONDecodeError', failed['detail'])
        # Goal and proposal items are not tickets: the graph still builds and has no node for them.
        nodes = {n['id'] for n in control_plane_api.graph(self.home_dir, self.repo)['nodes']}
        self.assertEqual(nodes, {'DONE-1'})
        self.assertIn('factory.py goal replan --goal BAD --reviewer "NAME" --note "..."', failed['command'])
        # A later successful run clears the planner failure; its empty answer leaves the goal idle.
        with records.connect(self.home_dir) as con:
            records.record(con, records.subject('goal', 'BAD'), 'OPEN', {'action': 'planner_run', 'run': 2})
            records.record(con, records.subject('goal', 'BAD'), 'OPEN',
                           {'action': 'planner_result', 'run': 2, 'proposed': 0, 'invalid': 0, 'first_invalid': None,
                            'complete': False, 'complete_ignored': None})
        items = control_plane_api.queue(self.home_dir, self.repo)['items']
        self.assertEqual([i['need'] for i in items if i.get('subject') == 'goal:BAD'], ['planner idle'])
        # A closed goal asks for nothing.
        with records.connect(self.home_dir) as con:
            goals.set_goal_state(con, 'DONE', 'CLOSED', reviewer='ann', note='done')
        items = control_plane_api.queue(self.home_dir, self.repo)['items']
        self.assertNotIn('goal:DONE', {i.get('subject') for i in items})

    def set_planner(self, spec):
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        if spec is None:
            del c['commands']['planner']
        else:
            c['commands']['planner'] = spec
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()

    def oversized_skill(self):
        """A planner skill that passes the toolchain check but cannot go into a prompt."""
        skill = self.home / 'big-skill' / 'SKILL.md'
        skill.parent.mkdir(exist_ok=True)
        skill.write_text('---\nname: factory-planner\n---\n' + 'x' * (70 * 1024), encoding='utf-8')
        return str(skill)

    def test_open_goal_without_usable_planner_does_not_stop_ticket_work(self):
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        unreadable = dict(c['commands']['planner'], role_skills={'planner': self.oversized_skill()})
        for case, spec in (('no command', None), ('unreadable skill', unreadable)):
            with self.subTest(case=case):
                self.set_planner(spec)
                gid, tid = 'G' + str(len(case)), 'T' + str(len(case))
                self.add_goal(gid)
                self.add(tid)
                stop = self.pilot('--execute')[-1]
                self.assertTrue(stop['reason'].startswith('quiescent'), stop)
                self.assertEqual(stop['states'][tid], 'READY')
                self.assertEqual(self.goal_row(gid)['planner_runs'], 0)
                item = next(i for i in stop['inbox'] if i.get('subject') == 'goal:' + gid)
                self.assertEqual(item['need'], 'planner unavailable')
                self.assertIn('configure.py --route planner=', item['command'])
                self.assertNotIn('--repo', item['command'])
                queued = {i.get('subject'): i for i in control_plane_api.queue(self.home_dir, self.repo)['items']}
                self.assertEqual(queued['goal:' + gid]['category'], 'Planner failure')

    def test_unreadable_planner_skill_is_a_counted_failure(self):
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        self.set_planner(dict(c['commands']['planner'], role_skills={'planner': self.oversized_skill()}))
        self.add_goal()
        result = json.loads(self.cli('plan', '--goal', 'G', '--execute', code=1).stdout)
        self.assertIn('Planner skill unavailable', result['error'])
        self.assertEqual(self.goal_row()['planner_runs'], 1)
        self.assertIn('changed', json.loads(self.cli('plan', '--goal', 'G').stdout)['reason'])

    def test_chain_approved_at_once_wakes_planner_only_when_no_approved_work_can_run(self):
        self.add_goal()
        self.pilot('--execute')
        for pid in ('G-A', 'G-B'):
            self.cli('proposal', 'approve', '--id', pid, '--reviewer', 'ann', '--note', 'both steps')
        events = self.pilot('--execute')
        # A is READY and B waits on it: nothing new for the planner yet.
        self.assertEqual(events[-1]['states'], {'G-A': 'READY', 'G-B': 'PENDING'})
        self.assertEqual(self.plan_steps(events), [])
        self.git('merge', '--ff-only', '-q', self.states()['G-A']['head_sha'])
        events = self.pilot('--execute')
        self.assertEqual(events[-1]['states'], {'G-A': 'MERGED', 'G-B': 'READY'})
        self.assertEqual(len(self.plan_steps(events)), 1)
        self.assertEqual(self.goal_row()['planner_runs'], 2)

    def item(self, items, gid):
        [found] = [i for i in items if i.get('subject') == 'goal:' + gid]
        return found

    def test_stalled_goal_is_listed_with_a_command_that_unblocks_it(self):
        cases = {'INV': 'PROPOSE_OUTSIDE', 'EMPTY': 'NOTHING TO DO', 'IGN': 'BARE_CLAIM', 'FAIL': 'GARBAGE'}
        for gid, objective in cases.items():
            self.add_goal(gid, objective=objective)
        stop = self.pilot('--execute')[-1]
        self.assertTrue(stop['reason'].startswith('quiescent'), stop)
        items = stop['inbox']
        self.assertEqual({gid: self.item(items, gid)['need'] for gid in cases},
                         {'INV': 'planner idle', 'EMPTY': 'planner idle', 'IGN': 'planner idle', 'FAIL': 'planner failed'})
        self.assertIn('proposed 0, 1 invalid (first: Paths outside goal INV', self.item(items, 'INV')['detail'])
        self.assertIn('proposed 0, 0 invalid', self.item(items, 'EMPTY')['detail'])
        self.assertIn('complete ignored: complete without a complete_rationale', self.item(items, 'IGN')['detail'])
        for gid in cases:
            self.assertIn(f'factory.py goal replan --goal {gid} --reviewer "NAME" --note "..."', self.item(items, gid)['command'])
            self.assertNotIn('--repo', self.item(items, gid)['command'])
        queued = {i.get('subject'): i for i in control_plane_api.queue(self.home_dir, self.repo)['items']}
        self.assertEqual((queued['goal:EMPTY']['category'], queued['goal:EMPTY']['priority']), ('Planner idle', 'normal'))
        # The command shown wakes the planner, which reads the owner's note.
        for gid in cases:
            self.cli('goal', 'replan', '--goal', gid, '--reviewer', 'ann', '--note', 'REPLAN-NOTE ' + gid)
            self.assertTrue(json.loads(self.cli('plan', '--goal', gid).stdout)['eligible'])
        listed = json.loads(self.cli('inbox').stdout)['inbox']
        self.assertFalse([i for i in listed if i.get('subject', '').startswith('goal:')])
        self.pilot('--execute')
        prompts = sorted((self.home_dir / 'logs').glob('planner-INV-*/planner-prompt.txt'))
        self.assertEqual(len(prompts), 2)
        self.assertIn('REPLAN-NOTE INV', prompts[-1].read_text(encoding='utf-8'))
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])

    def test_spent_planner_budget_is_listed_and_more_runs_can_be_granted(self):
        self.add_goal(objective='NOTHING TO DO', max_planner_runs=1)
        self.pilot('--execute')
        item = self.item(json.loads(self.cli('inbox').stdout)['inbox'], 'G')
        self.assertEqual(item['need'], 'planner idle')
        self.assertIn('planner budget spent: 1 of 1 runs', item['detail'])
        self.assertIn('factory.py goal replan --goal G --extra-runs 2 --reviewer "NAME" --note "..."', item['command'])
        # A replan without more runs leaves the budget spent; the item stays.
        self.cli('goal', 'replan', '--goal', 'G', '--reviewer', 'ann', '--note', 'try again')
        self.assertIn('budget', json.loads(self.cli('plan', '--goal', 'G').stdout)['reason'])
        self.assertEqual(self.item(json.loads(self.cli('inbox').stdout)['inbox'], 'G')['need'], 'planner idle')
        reply = json.loads(self.cli('goal', 'replan', '--goal', 'G', '--extra-runs', '2', '--reviewer', 'ann',
                                    '--note', 'two more').stdout)
        self.assertEqual((reply['planner_runs'], reply['max_planner_runs']), (1, 3))
        self.assertTrue(json.loads(self.cli('plan', '--goal', 'G').stdout)['eligible'])
        self.cli('goal', 'replan', '--goal', 'G', '--extra-runs', '48', '--reviewer', 'ann', '--note', 'n', code=2)
        self.cli('goal', 'replan', '--goal', 'G', '--reviewer', 'ann', code=2)
        with records.connect(self.home_dir) as con:
            goals.set_goal_state(con, 'G', 'ABANDONED', reviewer='ann', note='stop')
        self.cli('goal', 'replan', '--goal', 'G', '--reviewer', 'ann', '--note', 'n', code=2)

    def test_abandoned_or_closed_goal_proposals_stop_asking_for_approval(self):
        self.add_goal()
        self.pilot('--execute')
        self.assertEqual({p['state'] for p in self.proposals().values()}, {'PROPOSED'})
        reply = json.loads(self.cli('goal', 'abandon', '--goal', 'G', '--reviewer', 'ann', '--note', 'wrong plan').stdout)
        self.assertEqual(reply['invalidated'], ['G-A', 'G-B'])
        self.assertEqual({(p['state'], p['reason']) for p in self.proposals().values()}, {('INVALID', 'goal abandoned')})
        with self.db() as con:
            events = [json.loads(r['details']) for r in con.execute(
                "SELECT details FROM events WHERE ticket_id='proposal:G-A' ORDER BY sequence")]
        self.assertEqual(events[-1], {'action': 'invalidate', 'goal': 'G', 'reason': 'goal abandoned'})
        # A proposal left PROPOSED under a goal that no longer plans (an older ledger) is not offered either.
        self.add_goal('H', objective='PROPOSE_CHAIN', paths=['src'])
        self.cli('plan', '--goal', 'H', '--execute')
        with self.db() as con:
            con.execute("UPDATE goals SET state='CLOSED' WHERE id='H'")
        listed = json.loads(self.cli('inbox').stdout)['inbox']
        self.assertFalse([i for i in listed if i.get('need') == 'approve plan'])
        self.assertFalse([i for i in control_plane_api.queue(self.home_dir, self.repo)['items'] if i.get('need') == 'approve plan'])
        self.assertEqual(control_plane_api.graph(self.home_dir, self.repo)['proposals'], [])
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', '--note', 'n', code=2)
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])

    def test_closing_goal_invalidates_its_pending_proposals(self):
        self.add_goal(objective='COMPLETE')
        self.add_ticket(ticket('G-1', ['src/a.py']))
        with self.db() as con:
            con.execute("UPDATE tickets SET state='MERGED'")
        self.cli('plan', '--goal', 'G', '--execute')
        self.assertEqual(self.goal_row()['state'], 'COMPLETE_PROPOSED')
        with self.db() as con:  # a proposal still pending when the owner closes the goal
            con.execute("INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,created) "
                        "VALUES('G-LATE','G',1,'{}','r','[]','PROPOSED',0)")
        reply = json.loads(self.cli('goal', 'close', '--goal', 'G', '--reviewer', 'ann', '--note', 'done').stdout)
        self.assertEqual(reply['invalidated'], ['G-LATE'])
        self.assertEqual(self.proposals()['G-LATE']['reason'], 'goal closed')

    def test_lateral_chain_end_to_end(self):
        self.add_goal()
        self.pilot('--execute')
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', '--note', 'first step')
        events = self.pilot('--execute')
        self.assertEqual(self.plan_steps(events), [])  # G-B still awaits a decision
        self.assertEqual(self.states()['G-A']['state'], 'READY')
        stop = events[-1]
        self.assertEqual(self.needs(stop['inbox']), {'G-A': 'publish or merge', 'proposal:G-B': 'approve plan'})
        # The owner merges A and approves B.
        self.git('merge', '--ff-only', '-q', self.states()['G-A']['head_sha'])
        self.cli('proposal', 'approve', '--id', 'G-B', '--reviewer', 'ann', '--note', 'second step')
        events = self.pilot('--execute')
        self.assertEqual(events[-1]['states'], {'G-A': 'MERGED', 'G-B': 'READY'})
        # B's builder saw A's handoff as upstream data.
        prompt = next((self.home_dir / 'logs').glob('G-B-*/builder-prompt.txt')).read_text(encoding='utf-8')
        self.assertIn('<<DATA UPSTREAM', prompt)
        self.assertIn('fixture handoff summary', prompt)
        # Settled work changed the goal, so the planner woke once and proposed nothing new.
        self.assertEqual(len(self.plan_steps(events)), 1)
        self.assertEqual(self.goal_row()['planner_runs'], 2)
        self.assertEqual(set(self.proposals()), {'G-A', 'G-B'})
        # A no-op pass does not wake it again.
        events = self.pilot('--execute')
        self.assertEqual(self.plan_steps(events), [])
        self.assertEqual(self.goal_row()['planner_runs'], 2)
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])


if __name__ == '__main__':
    unittest.main()
