import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import FactoryError, locations
import goals
import records
import test_factory


class GoalTests(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add

    def goal_file(self, **over):
        g = {'id': 'G1', 'objective': 'Ship the widget', 'acceptance': ['Widget works'], 'paths': ['src', 'docs/w.md']}
        g.update(over)
        f = self.home / (g.get('id', 'x') + '-goal.json') if isinstance(g.get('id'), str) else self.home / 'bad-goal.json'
        f.write_text(json.dumps(g), encoding='utf-8')
        return str(f)

    def goal(self, *args, code=0):
        return self.cli('goal', *args, code=code)

    def add_goal(self, **over):
        self.goal('add', '--file', self.goal_file(**over))

    def person(self, action, goal='G1', note='because'):
        return self.goal(action, '--goal', goal, '--reviewer', 'Ann', '--note', note)

    def db(self):
        # records.connect commits and closes; Windows cannot delete a ledger that is still open.
        return records.connect(locations(self.repo)[1])

    def one(self, sql):
        with self.db() as con:
            return con.execute(sql).fetchall()

    def force_state(self, state, goal='G1'):
        with self.db() as con:
            con.execute('UPDATE goals SET state=? WHERE id=?', (state, goal))

    def test_goal_add_list_show(self):
        self.add_goal()
        listed = json.loads(self.goal('list').stdout)['goals']
        self.assertEqual([g['id'] for g in listed], ['G1'])
        shown = json.loads(self.goal('show', '--goal', 'G1').stdout)
        self.assertEqual(shown['state'], 'OPEN')
        self.assertEqual(shown['goal']['max_tickets'], 8)
        self.assertEqual(shown['goal']['max_planner_runs'], 8)
        self.assertEqual(shown['planner_runs'], 0)
        self.goal('add', '--file', self.goal_file(), code=2)  # duplicate id
        self.goal('show', '--goal', 'nope', code=2)

    def test_goal_path_rules_refuse_dot_glob_protected(self):
        for bad in ('.', '/abs', 'a/../b', 'src/*.py', '.github', '.github/workflows/x.yml', 'a\x01b', ''):
            with self.subTest(path=bad):
                self.goal('add', '--file', self.goal_file(paths=[bad]), code=2)
        self.goal('add', '--file', self.goal_file(paths=[]), code=2)
        self.goal('add', '--file', self.goal_file(max_tickets=51), code=2)
        self.goal('add', '--file', self.goal_file(max_planner_runs=0), code=2)
        self.goal('add', '--file', self.goal_file(objective=' '), code=2)
        self.assertEqual(json.loads(self.goal('list').stdout)['goals'], [])

    def test_goal_transitions_and_reopen_keeps_runs(self):
        self.add_goal()
        with self.db() as con:
            con.execute('UPDATE goals SET planner_runs=3')
        self.goal('close', '--goal', 'G1', '--reviewer', 'Ann', '--note', 'x', code=2)  # OPEN cannot close
        self.force_state('COMPLETE_PROPOSED')
        self.person('reopen', note='more to do')
        shown = json.loads(self.goal('show', '--goal', 'G1').stdout)
        self.assertEqual((shown['state'], shown['planner_runs']), ('OPEN', 3))
        self.person('abandon')
        self.assertEqual(json.loads(self.goal('show', '--goal', 'G1').stdout)['state'], 'ABANDONED')
        self.goal('reopen', '--goal', 'G1', '--reviewer', 'Ann', '--note', 'x', code=2)

    def test_close_requires_complete_proposed_and_reviewer_note(self):
        self.add_goal()
        self.goal('close', '--goal', 'G1', '--reviewer', 'Ann', '--note', 'x', code=2)
        self.force_state('COMPLETE_PROPOSED')
        self.goal('close', '--goal', 'G1', '--note', 'x', code=2)
        self.goal('close', '--goal', 'G1', '--reviewer', ' ', '--note', 'x', code=2)
        self.goal('close', '--goal', 'G1', '--reviewer', 'Ann', code=2)
        self.person('close')
        self.assertEqual(json.loads(self.goal('show', '--goal', 'G1').stdout)['state'], 'CLOSED')

    def test_ticket_goal_scope_enforced(self):
        self.add_goal()
        self.add('T1', paths=['src/a.py'], code=0)
        t = self.add_with_goal
        t(id='T2', goal='G1', paths=['src/a.py'])
        t(id='T3', goal='G1', paths=['docs/w.md'])
        t(id='T4', goal='G1', paths=['other/a.py'], code=2)
        t(id='T5', goal='NOPE', paths=['src/a.py'], code=2)
        t(id='T6', goal=7, paths=['src/a.py'], code=2)
        self.force_state('COMPLETE_PROPOSED')
        t(id='T7', goal='G1', paths=['src/b.py'], code=2)
        self.assertEqual(self.one('SELECT COUNT(*) FROM tickets')[0][0], 3)

    def add_with_goal(self, id, goal, paths, code=0):
        t = {'id': id, 'title': 'x', 'description': 'd', 'acceptance': ['a'], 'paths': paths, 'depends_on': [],
             'role': 'backend', 'goal': goal}
        t['spec'] = {key: {'impact': 'Fixture scope', 'acceptance': ['Fixture contract holds']} for key in ('ui', 'api', 'data', 'cross_cutting')}
        f = self.home / (id + '.json'); f.write_text(json.dumps(t), encoding='utf-8')
        self.cli('add', '--ticket', str(f), code=code)

    def test_goal_events_use_prefixed_subject(self):
        self.add_goal()
        self.force_state('COMPLETE_PROPOSED')
        self.person('close', note='done')
        rows = self.one("SELECT ticket_id,state,details FROM events WHERE ticket_id LIKE 'goal:%' ORDER BY sequence")
        self.assertEqual([(r[0], r[1]) for r in rows], [('goal:G1', 'OPEN'), ('goal:G1', 'CLOSED')])
        self.assertEqual(json.loads(rows[1][2]), {'action': 'close', 'reviewer': 'Ann', 'note': 'done'})
        self.assertEqual(json.loads(rows[0][2])['action'], 'add')
        self.cli('ledger-verify')

    def make_old_ledger(self):
        # A ledger from before goals, handoffs and versioned migrations (user_version 0).
        with self.db() as con:
            con.execute('DROP TABLE goals')
            con.execute('ALTER TABLE tickets DROP COLUMN handoff_json')
            con.execute('DROP TABLE schema_migrations')
            con.execute('PRAGMA user_version=0')

    def columns(self):
        return {r[1] for r in self.one('PRAGMA table_info(tickets)')}

    def test_old_ledger_upgrades_on_next_locked_command(self):
        self.make_old_ledger()
        self.assertNotIn('handoff_json', self.columns())
        self.add('T1')
        self.assertIn('handoff_json', self.columns())
        self.assertTrue(self.one("SELECT 1 FROM sqlite_master WHERE name='goals'"))

    def test_goal_list_on_old_ledger_is_empty(self):
        self.make_old_ledger()
        self.assertEqual(json.loads(self.goal('list').stdout)['goals'], [])
        self.goal('show', '--goal', 'G1', code=2)
        self.assertFalse(self.one("SELECT 1 FROM sqlite_master WHERE name='goals'"))

    def test_complete_proposed_transition_is_exposed(self):
        self.add_goal()
        with records.connect(locations(self.repo)[1]) as con:
            goals.set_goal_state(con, 'G1', 'COMPLETE_PROPOSED')
            with self.assertRaises(FactoryError):
                goals.set_goal_state(con, 'G1', 'COMPLETE_PROPOSED')
        self.assertTrue(goals.goal_paths_cover({'paths': ['src']}, ['src/a.py']))
        self.assertFalse(goals.goal_paths_cover({'paths': ['src']}, ['srcx/a.py']))


if __name__ == '__main__':
    unittest.main()
