"""Failed approaches in builder prompts, and goal and ticket records in the console API."""
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import control_plane_api as api  # noqa: E402
import instructions  # noqa: E402
from ledger_view import server  # noqa: E402
import records  # noqa: E402
from runtime import locations  # noqa: E402
import test_factory  # noqa: E402


def ledger(home):
    con = sqlite3.connect(home / 'ledger.sqlite3')
    con.row_factory = sqlite3.Row
    return con


class KnowledgeApi(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states

    def seed_goal(self):
        """Goal G1 with one ticket, one asset and one failed exploration row."""
        home = locations(self.repo)[1]
        goal = {'id': 'G1', 'title': 'Goal one', 'paths': ['src']}
        t = {'id': 'T1', 'title': 'First', 'paths': ['src/a.py'], 'goal': 'G1'}
        with records.connect(home) as con:
            con.execute("INSERT INTO goals(id,goal_json,state,created,updated) VALUES('G1',?,'OPEN',1,1)", (json.dumps(goal),))
            records.record(con, 'goal:G1', 'OPEN', {'action': 'add'})
            con.execute("INSERT INTO tickets(id,ticket,state,updated,attempts,handoff_json) VALUES('T1',?,'BLOCKED',0,2,?)",
                        (json.dumps(t), json.dumps({'schema': 1, 'summary': 'did a thing', 'interfaces': [], 'caveats': []})))
            con.execute("INSERT INTO assets(goal_id,ticket_id,head_sha,kind,name,path,source,status,at) "
                        "VALUES('G1','T1','abc','file','a.py','src/a.py','controller','candidate',1)")
            con.execute("INSERT INTO exploration(goal_id,ticket_id,attempt,outcome,verdict,fingerprint,summary,at) "
                        "VALUES('G1','T1',2,'BLOCKED','FAIL','fp1','import cycle between a and b',1)")
        return home

    def builder_context(self, ticket, budget=None):
        import context_window as cw
        import evidence
        from runtime import config
        home = locations(self.repo)[1]
        c = config(self.repo)
        spec = c['commands']['backend']
        items = instructions.builder_items(c, ticket, {'attempts': 0}, home, None, spec, repo=self.repo)
        logs = home / 'logs' / (ticket['id'] + '-ctx-' + str(len(list((home / 'logs').glob(ticket['id'] + '-ctx-*')))))
        logs.mkdir(parents=True)
        out = cw.assemble(home, c, ticket['id'], items, spec, logs, evidence.toolchain_identity(c), budget=budget)
        with records.connect(home) as con:
            events = [json.loads(r['details']) for r in con.execute(
                'SELECT details FROM events WHERE ticket_id=? ORDER BY sequence', (ticket['id'],))]
        return items, out, [e for e in events if e.get('action') == 'compact_boundary']

    def test_builder_retry_prompt_lists_failed_approach(self):
        import context_window as cw
        home = self.seed_goal()
        ticket = {'id': 'T2', 'title': 'Second', 'paths': ['src/b.py'], 'goal': 'G1', 'role': 'backend'}
        items, out, boundaries = self.builder_context(ticket)
        rows = [i for i in items if i.kind == 'exploration']
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].id.startswith('exploration:'))
        self.assertEqual(rows[0].label, 'FAILED_APPROACHES')
        self.assertEqual(rows[0].meta, {'ticket': 'T1', 'attempt': 2, 'outcome': 'BLOCKED'})
        self.assertIn('<<DATA FAILED_APPROACHES', out.text)
        self.assertIn('import cycle between a and b', out.text)
        self.assertEqual(boundaries, [])
        other = {'id': 'X', 'paths': ['zzz/q.py'], 'role': 'backend'}
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        self.assertNotIn('FAILED_APPROACHES', cw.render(instructions.builder_items(
            c, other, {'attempts': 0}, home, None, c['commands']['backend'], repo=self.repo)))
        # Many long rows are reduced to the budget, with the fences kept well-formed.
        with records.connect(home) as con:
            for i in range(10):
                con.execute("INSERT INTO exploration(goal_id,ticket_id,attempt,outcome,fingerprint,summary,at) "
                            "VALUES('G1','T1',?,'REJECTED','f','" + 'x' * 600 + "',2)", (i,))
        items, out, boundaries = self.builder_context(ticket, budget=300)
        self.assertEqual(len([i for i in items if i.kind == 'exploration']), 10)
        self.assertGreater(out.unpinned_tokens, 300)
        self.assertTrue(boundaries)
        self.assertLessEqual(boundaries[-1]['after_tokens'], 300)
        self.assertEqual(out.text.count('<<DATA '), out.text.count('<<END '))

    def test_builder_prompt_includes_block_only_when_nonempty(self):
        self.add('A', title='REJECT')
        self.cli('run', '--execute', code=1)
        self.cli('retry', '--ticket', 'A')
        self.cli('run', '--execute', code=1)
        home = locations(self.repo)[1]
        prompts = sorted((home / 'logs').glob('A-*/builder-prompt.txt'))
        texts = [p.read_text(encoding='utf-8') for p in prompts]
        self.assertGreaterEqual(len(texts), 2)
        self.assertNotIn('FAILED_APPROACHES', texts[0])
        self.assertIn('<<DATA FAILED_APPROACHES', texts[-1])

    def test_goal_detail_returns_records(self):
        home = self.seed_goal()
        d = api.goal_detail(home, self.repo, 'G1')
        self.assertEqual((d['state'], d['planner_runs'], d['proposals']), ('OPEN', 0, []))
        self.assertEqual(d['tickets'], [{'id': 'T1', 'title': 'First', 'state': 'BLOCKED', 'attempts': 2}])
        self.assertEqual([a['name'] for a in d['assets']], ['a.py'])
        self.assertEqual([e['summary'] for e in d['exploration']], ['import cycle between a and b'])
        self.assertEqual([g['id'] for g in api.goals(home, self.repo)['goals']], ['G1'])
        with self.assertRaises(KeyError):
            api.goal_detail(home, self.repo, 'NOPE')
        events = api.audit(home, self.repo, ticket='goal:G1')['events']
        self.assertEqual(len(events), 1)
        self.assertNotIn('goal:G1', {e['ticket'] for e in api.audit(home, self.repo)['events']})

    def test_ticket_detail_has_handoff_assets_exploration(self):
        home = self.seed_goal()
        d = api.ticket_detail(home, self.repo, 'T1')
        self.assertEqual(d['handoff']['summary'], 'did a thing')
        self.assertEqual([a['name'] for a in d['assets']], ['a.py'])
        self.assertEqual(d['exploration'][0]['fingerprint'], 'fp1')

    def test_old_ledger_without_new_tables_returns_empty_and_writes_nothing(self):
        home = Path(tempfile.mkdtemp())
        con = sqlite3.connect(home / 'ledger.sqlite3')
        con.execute('CREATE TABLE tickets (id TEXT PRIMARY KEY, ticket TEXT NOT NULL, state TEXT NOT NULL, branch TEXT, '
                    'worktree TEXT, base_sha TEXT, head_sha TEXT, review_json TEXT, error TEXT, owner_pid INTEGER, '
                    'owner_host TEXT, updated REAL NOT NULL, config_hash TEXT, checks_json TEXT, pr_url TEXT, '
                    'attempts INTEGER NOT NULL DEFAULT 0)')
        con.execute('CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, '
                    'state TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL)')
        con.execute("INSERT INTO tickets(id,ticket,state,updated) VALUES('O','{\"id\":\"O\",\"title\":\"old\"}','PENDING',0)")
        con.commit(); con.close()
        before = (home / 'ledger.sqlite3').read_bytes()
        self.assertEqual(api.goals(home, None), {'goals': []})
        with self.assertRaises(KeyError):
            api.goal_detail(home, None, 'G1')
        d = api.ticket_detail(home, None, 'O')
        self.assertEqual((d['handoff'], d['assets'], d['exploration']), (None, [], []))
        self.assertEqual((home / 'ledger.sqlite3').read_bytes(), before)

    def test_routes_serve_goal_and_goals(self):
        home = self.seed_goal()
        httpd = server(home, 0, repo=self.repo)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            port = httpd.server_port

            def get(path):
                con = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                con.request('GET', path, headers={'Host': f'127.0.0.1:{port}'})
                r = con.getresponse()
                return r.status, json.loads(r.read())
            self.assertEqual(get('/api/goals')[1]['goals'][0]['id'], 'G1')
            status, data = get('/api/goal?id=G1')
            self.assertEqual((status, data['tickets'][0]['id']), (200, 'T1'))
            self.assertEqual(get('/api/goal?id=NOPE')[0], 404)
            self.assertEqual(get('/api/ticket?id=T1')[1]['handoff']['summary'], 'did a thing')
        finally:
            httpd.shutdown(); httpd.server_close()


if __name__ == '__main__':
    unittest.main()
