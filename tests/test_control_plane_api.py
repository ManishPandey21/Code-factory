import http.client
import json
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import control_plane_api as api
from ledger_view import server
from runtime import locations
import test_approval_policy
import test_assurance
import test_factory


class ControlPlaneApi(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure
    configure_policy = test_approval_policy.PolicyIntegration.configure_policy

    def build(self):
        """A, high risk: waits for a person. B, medium: approved by policy. C: escalated failure. D waits on B."""
        self.configure_policy()
        self.add('A'); self.add('B'); self.add('C', title='REPAIR ALWAYS'); self.add('D', depends=['B'])
        self.cli('autopilot', '--execute')
        self.home_dir = locations(self.repo)[1]

    def test_queue_roster_and_detail_reflect_the_ledger(self):
        self.build()
        states = {t: r['state'] for t, r in self.states().items()}
        self.assertEqual(states, {'A': 'AWAITING_HUMAN', 'B': 'READY', 'C': 'BLOCKED', 'D': 'PENDING'})

        items = {i['ticket']: i for i in api.queue(self.home_dir, self.repo)['items']}
        self.assertEqual(items['C']['category'], 'Escalated failure')
        self.assertEqual(items['C']['priority'], 'critical')
        self.assertEqual(items['A']['category'], 'Risk approval')
        self.assertIn('exceeds policy maximum', items['A']['detail'])
        self.assertEqual(items['B']['category'], 'Publish or merge')
        self.assertNotIn('D', items)  # waiting on a merge is not a human decision
        self.assertEqual(api.queue(self.home_dir, self.repo)['items'][0]['ticket'], 'C')

        roster = api.roster(self.home_dir, self.repo)
        agents = {a['key']: a for a in roster['agents']}
        self.assertEqual(agents['backend']['kind'], 'builder')
        self.assertEqual(agents['backend']['assigned'], ['A', 'B', 'C', 'D'])
        self.assertEqual(agents['reviewer_security']['assigned'], ['A'])
        self.assertIn('B', agents['risk_assessor']['assigned'])
        self.assertTrue(all(a['status'] == 'idle' for a in roster['agents']))
        self.assertEqual(roster['subagent_budget'], 0)
        self.assertEqual(roster['controller'][1]['last_event']['event'], 'stop')

        a = api.ticket_detail(self.home_dir, self.repo, 'A')
        self.assertEqual(a['risk']['level'], 'high')
        self.assertIn('A.py', a['diff']['patch'])
        self.assertEqual(set(a['review']['lenses']), {'standards', 'spec', 'security'})
        self.assertTrue(a['review']['lenses']['spec']['checks'])
        self.assertIn('builder.log', a['logs']['tails'])
        approve = a['commands']['approve']
        self.assertEqual(approve[2:4], ['approve', '--repo'])
        self.assertIn(a['head'], approve); self.assertIn(a['risk']['digest'], approve)
        self.assertIn('{reviewer}', approve)
        b = api.ticket_detail(self.home_dir, self.repo, 'B')
        self.assertEqual(b['approval']['decided_by'], 'policy')
        self.assertNotIn('approve', b['commands'])
        self.assertIn('retry', api.ticket_detail(self.home_dir, self.repo, 'C')['commands'])
        with self.assertRaises(KeyError):
            api.ticket_detail(self.home_dir, self.repo, 'NOPE')

    def test_graph_layers_dependencies_and_names_who_holds_each_ticket(self):
        self.build()
        self.cli('hold', '--ticket', 'D', '--hold-version', '0', '--reason', 'compliance')
        g = api.graph(self.home_dir, self.repo)
        nodes = {n['id']: n for n in g['nodes']}
        self.assertEqual({k: n['layer'] for k, n in nodes.items()}, {'A': 0, 'B': 0, 'C': 0, 'D': 1})
        self.assertEqual(g['edges'], [{'from': 'B', 'to': 'D', 'met': False, 'known': True}])
        self.assertEqual(nodes['D']['unmet'], ['B'])  # READY is not merged: the dispatcher's rule
        self.assertEqual({k: n['phase'] for k, n in nodes.items()},
                         {'A': 'blocked', 'B': 'done', 'C': 'blocked', 'D': 'blocked'})  # a hold is blocked on a human
        self.assertEqual(nodes['A']['holder']['kind'], 'human')
        self.assertEqual(nodes['C']['holder']['reason'], 'diagnose')
        self.assertEqual((nodes['D']['holder']['kind'], nodes['D']['hold_reason']), ('human', 'compliance'))
        self.assertIn('reviewer_security', nodes['A']['agents'])
        self.assertEqual(nodes['B']['verdicts']['spec'], 'PASS')

    def test_floor_counts_state_changes_inside_the_window_only(self):
        self.build()
        self.cli('hold', '--ticket', 'D', '--hold-version', '0', '--reason', 'compliance')
        f = api.floor(self.home_dir, self.repo, window=3600)
        t = f['throughput']
        self.assertEqual((t['ready'], t['merged'], t['first_pass']), (1, 0, 1))  # B, policy-approved, never blocked
        self.assertEqual(t['failed'], 1)  # C
        self.assertEqual(t['human_wait_samples'], 1)  # B left AWAITING_HUMAN; A is still waiting
        self.assertIsNone(t['median_merge_wait_seconds'])  # nothing merged: no number, not zero
        self.assertGreaterEqual(t['median_lead_seconds'], 0)
        self.assertEqual(len(f['series']), 12)
        self.assertEqual(sum(b['passed'] for b in f['series']), 1)
        self.assertEqual(sum(b['to_human'] for b in f['series']), 2)  # A and B
        self.assertEqual(f['wip'], {'AWAITING_HUMAN': 1, 'READY': 1, 'BLOCKED': 1, 'HELD': 1})
        self.assertEqual(f['waiting_on_human']['count'], 4)
        self.assertGreaterEqual(f['waiting_on_human']['oldest_seconds'], 0)
        self.assertNotIn(('D', 'PENDING'), [(e['ticket'], e['state']) for e in f['recent'] if e['previous'] == 'PENDING'])
        self.assertEqual(f['heartbeat']['autopilot_last']['event'], 'stop')

        later = api.floor(self.home_dir, self.repo, now=f['now'] + 7200, window=3600)
        self.assertEqual(later['throughput']['ready'], 0)
        self.assertEqual(sum(b['passed'] + b['failed'] + b['to_human'] for b in later['series']), 0)
        self.assertGreater(later['waiting_on_human']['oldest_seconds'], 7000)  # A has waited over two hours
        with self.assertRaises(ValueError):
            api.floor(self.home_dir, self.repo, window=60)

    def test_http_routes_are_loopback_only_and_read_only(self):
        self.build()
        before = self.states()
        httpd = server(self.home_dir, 0, repo=self.repo)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            port = httpd.server_port
            def get(path, host=None):
                con = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                con.request('GET', path, headers={'Host': host or f'127.0.0.1:{port}'})
                response = con.getresponse()
                return response.status, json.loads(response.read())
            self.assertEqual(get('/api/agents')[0], 200)
            status, data = get('/api/queue')
            self.assertEqual((status, data['items'][0]['ticket']), (200, 'C'))
            self.assertEqual(get('/api/ticket?id=A')[1]['id'], 'A')
            self.assertEqual(len(get('/api/graph')[1]['nodes']), 4)
            self.assertEqual(len(get('/api/floor?window=604800')[1]['series']), 28)
            self.assertEqual(get('/api/floor?window=5')[0], 400)
            self.assertEqual(get('/api/ticket?id=NOPE')[0], 404)
            self.assertEqual(get('/api/queue', host='evil.example:80')[0], 403)
        finally:
            httpd.shutdown(); httpd.server_close()
        self.assertEqual(self.states(), before)


if __name__ == '__main__':
    unittest.main()
