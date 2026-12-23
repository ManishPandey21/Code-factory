import http.client
import json
from pathlib import Path
import sqlite3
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
import test_planner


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
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['repair_policy']['auto'] = {'categories': ['lint', 'imports', 'test_naming', 'formatting']}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        self.add('A'); self.add('B'); self.add('C', title='LINT REPAIR ALWAYS'); self.add('D', depends=['B'])
        self.cli('autopilot', '--execute')
        self.home_dir = locations(self.repo)[1]

    def test_ticket_detail_includes_context(self):
        import records
        self.build()
        detail = api.ticket_detail(self.home_dir, self.repo, 'B')
        self.assertEqual(detail['context'], {'breaker': {'open': False, 'failures': 0}, 'boundaries': []})
        with records.connect(self.home_dir) as con:
            records.record(con, 'B', 'READY', {'action': 'compact_boundary', 'layer': 'snip', 'items': []})
        context = api.ticket_detail(self.home_dir, self.repo, 'B')['context']
        self.assertEqual([b['layer'] for b in context['boundaries']], ['snip'])
        self.assertEqual(context['breaker'], {'open': False, 'failures': 0})

    def test_reject_command_carries_head_and_reason(self):
        self.build()
        for tid in ('A', 'D'):  # a candidate with a head, and a PENDING ticket without one
            detail = api.ticket_detail(self.home_dir, self.repo, tid)
            reject = detail['commands']['reject']
            self.assertEqual(reject[2], 'reject')
            self.assertEqual(reject[-4:], ['--expect-head', detail['head'] or 'none', '--reason', '{reason}'])
        self.assertTrue(api.ticket_detail(self.home_dir, self.repo, 'A')['head'])
        self.assertIsNone(api.ticket_detail(self.home_dir, self.repo, 'D')['head'])

    def test_refresh_offered_only_for_a_stale_candidate(self):
        self.add('A'); self.add('B'); self.cli('run', '--execute')
        home = locations(self.repo)[1]
        self.assertNotIn('refresh', api.ticket_detail(home, self.repo, 'B')['commands'])
        self.assertIn('publish', api.ticket_detail(home, self.repo, 'B')['commands'])
        self.git('merge', '--no-ff', '-q', '-m', 'merge A', self.states()['A']['head_sha'])
        self.cli('reconcile', '--execute')
        commands = api.ticket_detail(home, self.repo, 'B')['commands']
        self.assertEqual(commands['refresh'], ['python', 'factory.py', 'refresh', '--repo', str(self.repo), '--ticket', 'B'])
        self.assertNotIn('publish', commands)
        items = {i['ticket']: i for i in api.queue(home, self.repo)['items']}
        self.assertEqual(items['B']['need'], 'rebuild against current base')
        self.assertEqual(items['B']['category'], 'Rebuild')
        self.assertTrue(items['B']['detail'].startswith('Base changed'))

    def test_stale_risk_gate_offers_refresh_not_approve(self):
        self.configure()
        self.add('A', title='ASK_HUMAN fixture'); self.add('B', title='ASK_HUMAN fixture'); self.cli('run', '--execute')
        home = locations(self.repo)[1]
        self.assertEqual({t: r['state'] for t, r in self.states().items()}, {'A': 'AWAITING_HUMAN', 'B': 'AWAITING_HUMAN'})
        self.assertIn('approve', api.ticket_detail(home, self.repo, 'B')['commands'])
        self.git('merge', '--no-ff', '-q', '-m', 'merge A', self.states()['A']['head_sha'])
        self.cli('reconcile', '--execute')
        commands = api.ticket_detail(home, self.repo, 'B')['commands']
        self.assertNotIn('approve', commands)  # approve would refuse: the evidence no longer verifies
        self.assertIn('refresh', commands)
        items = {i['ticket']: i for i in api.queue(home, self.repo)['items']}
        self.assertEqual(items['B']['category'], 'Rebuild')
        self.assertIn('factory.py refresh --ticket B', items['B']['command'])
        # refresh refuses a held ticket, so it is not offered for one.
        self.cli('hold', '--ticket', 'B', '--hold-version', '0', '--reason', 'look first')
        commands = api.ticket_detail(home, self.repo, 'B')['commands']
        self.assertNotIn('refresh', commands)
        self.assertIn('release', commands)

    def test_currency_skips_rows_with_a_draft_pr(self):
        from unittest import mock
        rows = [{'id': 'B', 'state': 'READY', 'pr_url': 'https://github.com/o/r/pull/1'}]
        with mock.patch('evidence.candidate_currency', side_effect=AssertionError('must not verify')):
            api.currency(self.repo, {'base_ref': 'HEAD'}, rows)
        self.assertEqual((rows[0]['verification_current'], rows[0]['verification_error']), (False, None))
        self.assertIsNotNone(rows[0]['current_base'])

    def test_queue_keys_unique_for_breaker_and_risk_review(self):
        import records
        self.build()
        with records.connect(self.home_dir) as con:
            for _ in range(3):
                records.record(con, 'A', 'AWAITING_HUMAN', {'action': 'autocompact_failed'})
        items = api.queue(self.home_dir, self.repo)['items']
        a = [i for i in items if i['ticket'] == 'A']
        self.assertEqual(sorted(i['need'] for i in a), ['context breaker open', 'human risk review'])
        self.assertEqual({i['key'] for i in a}, {'A:context breaker open', 'A:human risk review'})
        keys = [i['key'] for i in items]
        self.assertEqual(len(keys), len(set(keys)))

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

    def _set_reviewing(self, tid):
        import sqlite3
        con = sqlite3.connect(self.home_dir / 'ledger.sqlite3')
        with con:
            con.execute("UPDATE tickets SET state='REVIEWING', review_json=NULL WHERE id=?", (tid,))
        con.close()

    def _lock(self, pid):
        import socket
        (self.home_dir / 'coordinator.lock').write_text(
            json.dumps({'pid': pid, 'host': socket.gethostname()}), encoding='utf-8')

    def test_a_ticket_in_flight_under_a_live_lock_is_not_a_human_decision(self):
        import os
        self.build()
        self._set_reviewing('B')
        self._lock(os.getpid())
        self.assertNotIn('B', {i['ticket'] for i in api.queue(self.home_dir, self.repo)['items']})
        node = {n['id']: n for n in api.graph(self.home_dir, self.repo)['nodes']}['B']
        self.assertEqual(node['holder']['kind'], 'reviewer')
        self.assertFalse(node['needs_human'])
        self._lock(2 ** 22 + 12345)  # an owner that has exited: the stale-ticket escalation stays
        items = {i['ticket']: i for i in api.queue(self.home_dir, self.repo)['items']}
        self.assertEqual(items['B']['need'], 'diagnose')
        (self.home_dir / 'coordinator.lock').unlink()
        self.assertIn('B', {i['ticket'] for i in api.queue(self.home_dir, self.repo)['items']})

    def test_review_marks_active_only_the_reviewers_the_ticket_uses(self):
        import os
        self.build()
        self._set_reviewing('B')
        self._lock(os.getpid())
        agents = {a['key']: a for a in api.roster(self.home_dir, self.repo)['agents']}
        active = sorted(k for k, a in agents.items() if 'B' in a['active'])
        self.assertNotIn('reviewer_security', active)  # B.py matches no security path
        self.assertIn('risk_assessor', active)  # the policy runs risk assessment after the lenses
        self.assertEqual(active, ['reviewer', 'risk_assessor'])  # standards and spec share the generic reviewer
        node = {n['id']: n for n in api.graph(self.home_dir, self.repo)['nodes']}['B']
        self.assertNotIn('reviewer_security', node['holder']['key'])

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

    def test_queue_uses_the_planner_escalation_and_graph_names_automatic_repair(self):
        from autopilot import ROUTINE_REMAINED
        self.build()
        items = {i['ticket']: i for i in api.queue(self.home_dir, self.repo)['items']}
        command = 'factory.py repair --ticket C --head ' + self.states()['C']['head_sha'] + ' --source review --execute'
        self.assertEqual(items['C']['detail'], ROUTINE_REMAINED.format(command=command))
        self.assertEqual(items['C']['command'], command)
        self.add('E', title='LINT REPAIR'); self.add('F', title='REPAIR')
        self.cli('run', '--execute', '--no-auto-repair', code=1)
        head = self.states()['F']['head_sha']
        item = {i['ticket']: i for i in api.queue(self.home_dir, self.repo)['items']}['F']
        command = 'factory.py repair --ticket F --head ' + head + ' --source review --execute'
        self.assertIn('need a person', item['detail'])
        self.assertEqual(item['command'], command)
        nodes = {n['id']: n for n in api.graph(self.home_dir, self.repo)['nodes']}
        self.assertEqual(nodes['E']['state'], 'BLOCKED')
        self.assertEqual(nodes['E']['holder'], {'kind': 'autopilot', 'key': 'autopilot', 'reason': 'retry or automatic repair'})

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

    def test_audit_attributes_filters_pages_and_checks_integrity(self):
        import sqlite3
        self.build()
        self.cli('hold', '--ticket', 'D', '--hold-version', '0', '--reason', 'compliance')
        full = api.audit(self.home_dir, self.repo)
        self.assertEqual(full['matched'], full['total'])
        self.assertEqual([e['sequence'] for e in full['events']], sorted((e['sequence'] for e in full['events']), reverse=True))
        approve = [e for e in full['events'] if e['type'] == 'approve']
        self.assertEqual([(e['ticket'], e['actor']) for e in approve], [('B', 'policy')])
        hold = [e for e in full['events'] if e['type'] == 'hold'][0]
        self.assertEqual((hold['ticket'], hold['actor'], hold['summary']), ('D', 'operator', 'hold: compliance'))
        self.assertTrue(any(e['actor'].startswith('reviewers:') and 'security' in e['actor'] for e in full['events']))
        self.assertEqual({e['ticket'] for e in api.audit(self.home_dir, self.repo, ticket='C')['events']}, {'C'})
        self.assertEqual(api.audit(self.home_dir, self.repo, q='compliance')['matched'], 1)
        self.assertTrue(all(e['actor'].startswith('reviewers') for e in api.audit(self.home_dir, self.repo, actor='reviewers')['events']))
        first = api.audit(self.home_dir, self.repo, limit=3)
        second = api.audit(self.home_dir, self.repo, limit=3, before=first['next_before'])
        self.assertEqual(len(first['events']), 3)
        self.assertLess(second['events'][0]['sequence'], first['events'][-1]['sequence'])
        self.assertTrue(all(c['ok'] for c in full['integrity']['checks']))
        self.assertTrue(full['integrity']['tamper_evident'])
        head = full['integrity']['digest_through'], full['integrity']['digest']
        self.assertEqual(head[0], full['total'])
        verified = self.cli('ledger-verify', '--expect', f'{head[0]}:{head[1]}')
        self.assertTrue(json.loads(verified.stdout)['anchor']['matched'])
        listed = [e for e in full['events'] if e['type'] == 'approve'][0]
        self.assertIn('expand the event', listed['details']['review_json'])  # pages stay small
        one = api.audit_event(self.home_dir, listed['sequence'])
        self.assertEqual(one['details']['review_json']['human_approval']['decided_by'], 'policy')
        with self.assertRaises(KeyError):
            api.audit_event(self.home_dir, 10_000)

        ledger = sqlite3.connect(self.home_dir / 'ledger.sqlite3')
        with ledger:  # an edited row passes the consistency checks; the hash chain catches it
            ledger.execute("UPDATE events SET details=? WHERE sequence=1", (json.dumps({'action': 'add', 'supersedes': ['X']}),))
        edited = api.audit(self.home_dir, self.repo)['integrity']
        chain = {c['id']: c for c in edited['checks']}['hash_chain']
        self.assertFalse(chain['ok'])
        self.assertIn('#1 was edited', chain['detail'])
        self.assertFalse(edited['tamper_evident'])
        self.assertTrue(all(c['ok'] for c in edited['checks'] if c['id'] != 'hash_chain'))
        failed = self.cli('ledger-verify', code=1)
        self.assertIn('#1 was edited', failed.stdout)
        with ledger:
            ledger.execute('DELETE FROM events WHERE sequence=2')
            ledger.execute("UPDATE tickets SET state='MERGED' WHERE id='A'")
        checks = {c['id']: c for c in api.audit(self.home_dir, self.repo)['integrity']['checks']}
        ledger.close()
        self.assertFalse(checks['sequence_contiguous']['ok'])
        self.assertIn('[2]', checks['sequence_contiguous']['detail'])
        self.assertFalse(checks['states_match_events']['ok'])
        self.assertFalse(checks['tickets_have_add_event']['ok'])  # B's add event was the one deleted

    def test_worktrees_report_dirty_missing_and_earlier_attempts(self):
        import shutil
        self.build()
        w = api.worktrees(self.home_dir, self.repo)
        status = {x['ticket']: x['status'] for x in w['worktrees']}
        self.assertEqual(status, {'A': 'retained', 'B': 'retained', 'C': 'retained'})
        self.assertEqual([e['ticket'] for e in w['earlier_attempts']], ['C'])  # the first attempt, before repair
        self.assertEqual(w['orphans'], [])
        paths = {x['ticket']: Path(x['path']) for x in w['worktrees']}
        (paths['A'] / 'stray.txt').write_text('left behind\n')
        shutil.rmtree(paths['B'])
        status = {x['ticket']: (x['status'], x['dirty_files']) for x in api.worktrees(self.home_dir, self.repo)['worktrees']}
        self.assertEqual(status['A'], ('dirty', 1))
        self.assertEqual(status['B'][0], 'missing')

    def test_runs_rebuild_agent_runs_from_retained_logs(self):
        import os
        self.build()
        data = api.runs(self.home_dir, self.repo)
        by = {}
        for r in data['runs']:
            by.setdefault((r['ticket'], r['role'], r['lens']), []).append(r)
        self.assertEqual(len(by[('C', 'builder', None)]), 2)  # first attempt, then the repair attempt
        self.assertEqual({r['verdict'] for r in by[('C', 'review', 'spec')]}, {'CHANGES_REQUIRED'})
        self.assertEqual(by[('A', 'review', 'security')][0]['agent'], 'reviewer_security')
        self.assertEqual(by[('A', 'builder', None)][0]['agent'], 'backend')
        self.assertTrue(all(r['status'] == 'finished' and r['seconds'] >= 0 for r in data['runs']))
        self.assertNotIn(('D', 'builder', None), by)  # never dispatched
        commands = {i['command'] for i in data['invocations']}
        self.assertTrue({'add', 'autopilot', 'run'} <= commands)
        self.assertTrue(all(i['outcome'] in ('ok', 'failed', 'error', 'interrupted', 'running', 'no_finish') for i in data['invocations']))

        run = by[('C', 'builder', None)][-1]
        tail = api.run_log(self.home_dir, run['directory'], 'builder', 'prompt')
        self.assertIn('REPAIR ALWAYS', tail['text'])
        directory = self.home_dir / 'logs' / run['directory']
        (directory / 'builder-result.json').unlink()  # C is BLOCKED, so a missing result is not "running"
        status = {r['id']: r['status'] for r in api.runs(self.home_dir, self.repo)['runs']}
        self.assertEqual(status[run['id']], 'no_result')

        (directory / 'risk.log').unlink()
        os.symlink('/etc/hostname', directory / 'risk.log')
        (directory / 'risk-result.json').unlink()
        os.symlink('/etc/hostname', directory / 'risk-result.json')
        risk = [r for r in api.runs(self.home_dir, self.repo)['runs'] if r['directory'] == run['directory'] and r['role'] == 'risk']
        self.assertEqual((risk[0]['status'], set(risk[0]['files'])), ('no_result', {'prompt'}))  # links ignored
        for bad in [('..', 'risk', 'log'), (run['directory'], '../../ledger', 'log'), (run['directory'], 'risk', 'db')]:
            with self.assertRaises(ValueError):
                api.run_log(self.home_dir, *bad)
        with self.assertRaises(KeyError):  # a symlink out of the log directory is not followed
            api.run_log(self.home_dir, run['directory'], 'risk', 'log')
        detail_logs = api.ticket_detail(self.home_dir, self.repo, 'C')['logs']
        self.assertIn('builder-prompt.txt', detail_logs['tails'])
        self.assertNotIn('risk.log', detail_logs['tails'])  # the ticket view does not follow it either
        self.assertNotIn('risk.log', {f['name'] for f in detail_logs['files']})

        earlier = by[('C', 'builder', None)][0]['directory']
        self.assertNotEqual(earlier, run['directory'])
        moved = self.home_dir / 'moved-attempt'
        (self.home_dir / 'logs' / earlier).rename(moved)
        os.symlink(moved, self.home_dir / 'logs' / earlier, target_is_directory=True)
        builders = [r for r in api.runs(self.home_dir, self.repo)['runs'] if (r['ticket'], r['role']) == ('C', 'builder')]
        self.assertEqual([r['directory'] for r in builders], [run['directory']])  # linked directory skipped

    def test_runs_include_builder_retry_and_compactor_runs(self):
        self.build()
        run = next(r for r in api.runs(self.home_dir, self.repo)['runs'] if (r['ticket'], r['role']) == ('A', 'builder'))
        directory = self.home_dir / 'logs' / run['directory']
        for prefix, result in (('builder-retry', '{}'), ('compactor-1', '{"summary": "s"}')):
            (directory / f'{prefix}-prompt.txt').write_text('prompt ' + prefix, encoding='utf-8')
            (directory / f'{prefix}.log').write_text('log ' + prefix, encoding='utf-8')
            (directory / f'{prefix}-result.json').write_text(result, encoding='utf-8')
        found = {r['prefix']: r for r in api.runs(self.home_dir, self.repo)['runs'] if r['directory'] == run['directory']}
        self.assertEqual((found['builder-retry']['role'], found['builder-retry']['lens'], found['builder-retry']['agent']),
                         ('builder', None, 'backend'))
        self.assertEqual((found['compactor-1']['role'], found['compactor-1']['lens'], found['compactor-1']['agent']),
                         ('compactor', None, 'compactor'))
        self.assertEqual({found[p]['status'] for p in ('builder-retry', 'compactor-1')}, {'finished'})
        for prefix in ('builder-retry', 'compactor-1'):
            self.assertEqual(api.run_log(self.home_dir, run['directory'], prefix, 'log')['text'], 'log ' + prefix)
            self.assertEqual(api.run_log(self.home_dir, run['directory'], prefix, 'prompt')['text'], 'prompt ' + prefix)
        with self.assertRaises(ValueError):
            api.run_log(self.home_dir, run['directory'], 'compactor-x', 'log')
        tails = api.ticket_detail(self.home_dir, self.repo, 'A')['logs']['tails']
        self.assertIn('builder-retry.log', tails)
        self.assertIn('compactor-1.log', tails)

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
            self.assertEqual(get('/api/audit?limit=2&type=add')[1]['events'][0]['type'], 'add')
            self.assertEqual(get('/api/audit?before=x')[0], 400)
            self.assertEqual(get('/api/audit?sequence=1')[1]['type'], 'add')
            self.assertEqual(get('/api/audit?sequence=99999')[0], 404)
            self.assertIn('worktrees', get('/api/worktrees')[1])
            runs = get('/api/runs')[1]['runs']
            self.assertTrue(runs)
            self.assertEqual(get(f"/api/run-log?dir={runs[0]['directory']}&run={runs[0]['prefix']}&kind=prompt")[0], 200)
            self.assertEqual(get('/api/run-log?dir=..&run=risk&kind=log')[0], 400)
            self.assertEqual(get('/api/ticket?id=NOPE')[0], 404)
            self.assertEqual(get('/api/queue', host='evil.example:80')[0], 403)
        finally:
            httpd.shutdown(); httpd.server_close()
        self.assertEqual(self.states(), before)


class GoalConsole(unittest.TestCase):
    """Goals, proposals and the planner as the console sees them."""
    setUp_factory = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    add_goal = test_planner.PlannerRunTests.add_goal
    states = test_factory.FactoryTests.states

    def setUp(self):
        test_planner.PlannerRunTests.setUp(self)
        self.home_dir = locations(self.repo)[1]

    def test_graph_groups_by_goal_and_includes_proposals(self):
        self.add('X')
        self.add_goal('G')
        self.cli('plan', '--goal', 'G', '--execute')
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', '--note', 'first step')
        g = api.graph(self.home_dir, self.repo)
        nodes = {n['id']: n for n in g['nodes']}
        self.assertEqual(set(nodes), {'X', 'G-A'})  # proposals are not tickets
        self.assertEqual((nodes['G-A']['goal'], nodes['X']['goal']), ('G', None))
        [goal] = g['goals']
        self.assertEqual((goal['id'], goal['state'], goal['objective'], goal['planner_runs']),
                         ('G', 'OPEN', 'PROPOSE_CHAIN', 1))
        self.assertEqual((goal['tickets'], goal['proposals']), (['G-A'], ['G-B']))
        [pending] = g['proposals']  # only proposals still waiting on the owner
        self.assertEqual((pending['id'], pending['goal'], pending['state'], pending['kind']),
                         ('G-B', 'G', 'PROPOSED', 'proposal'))
        self.assertEqual((pending['title'], pending['depends_on'], pending['layer']),
                         ('G chain step B HANDOFF', ['G-A'], 1))
        self.assertEqual(pending['rationale'], 'fixture plan')
        self.assertIn({'from': 'G-A', 'to': 'G-B', 'met': False, 'known': True, 'proposed': True}, g['edges'])
        # The proposal's detail names the exact owner commands.
        detail = api.goal_detail(self.home_dir, self.repo, 'G')
        p = {x['id']: x for x in detail['proposals']}['G-B']
        self.assertEqual(p['commands']['approve'], ['python', 'factory.py', 'proposal', 'approve', '--repo', str(self.repo),
                                                    '--id', 'G-B', '--reviewer', '{reviewer}', '--note', '{note}'])
        self.assertEqual(p['commands']['reject'][2:4], ['proposal', 'reject'])
        self.assertNotIn('approve', {x['id']: x for x in detail['proposals']}['G-A']['commands'])
        self.assertEqual(list(detail['commands']), ['replan', 'abandon'])  # a person replans or abandons an OPEN goal
        self.assertEqual(detail['commands']['abandon'][2:4], ['goal', 'abandon'])
        self.assertEqual(detail['commands']['replan'][2:4], ['goal', 'replan'])

    def test_goal_detail_resolves_each_derived_from_reference_to_its_row(self):
        self.add('X')
        self.add_goal('G')
        self.cli('plan', '--goal', 'G', '--execute')
        con = sqlite3.connect(self.home_dir / 'ledger.sqlite3')
        with con:
            asset = con.execute("INSERT INTO assets(goal_id,ticket_id,head_sha,kind,name,path,source,status,at) "
                                "VALUES('G','X','abc','symbol','price','pricing/core.py','ast','merged',1)").lastrowid
            tried = con.execute("INSERT INTO exploration(goal_id,ticket_id,attempt,head_sha,outcome,verdict,fingerprint,"
                                "summary,at) VALUES('G','X',2,'abc','BLOCKED','CHANGES_REQUIRED','fp1',"
                                "'<b>rounding</b> failed',1)").lastrowid
            refs = [f'asset:{asset}', f'exploration:{tried}', 'ticket:X', 'asset:999', 'exploration:x1', 'ticket:NOPE',
                    'commit:abc', 7, 'asset:\u00b2', 'exploration:' + '9' * 20, 'asset:\u0661']
            con.execute("UPDATE proposals SET derived_from=? WHERE id='G-A'", (json.dumps(refs),))
        con.close()
        before = self.states()
        detail = api.goal_detail(self.home_dir, self.repo, 'G')
        derived = {d['ref']: d for d in {x['id']: x for x in detail['proposals']}['G-A']['derived']}
        self.assertEqual(list(derived), ['asset:%d' % asset, 'exploration:%d' % tried, 'ticket:X', 'asset:999',
                                         'exploration:x1', 'ticket:NOPE', 'commit:abc', '7', 'asset:\u00b2',
                                         'exploration:' + '9' * 20, 'asset:\u0661'])
        self.assertEqual(derived[f'asset:{asset}'], {
            'ref': f'asset:{asset}', 'kind': 'asset', 'id': str(asset), 'found': True,
            'record': {'id': asset, 'goal_id': 'G', 'ticket_id': 'X', 'kind': 'symbol', 'name': 'price',
                       'path': 'pricing/core.py', 'source': 'ast', 'status': 'merged'}})
        self.assertEqual(derived[f'exploration:{tried}']['record'], {
            'id': tried, 'goal_id': 'G', 'ticket_id': 'X', 'attempt': 2, 'outcome': 'BLOCKED',
            'verdict': 'CHANGES_REQUIRED', 'fingerprint': 'fp1', 'summary': '<b>rounding</b> failed'})
        self.assertEqual(derived['ticket:X']['record'],
                         {'id': 'X', 'title': 'Implement fixture', 'state': 'PENDING', 'goal': None})
        for ref in ('asset:999', 'exploration:x1', 'ticket:NOPE', 'commit:abc', '7', 'asset:\u00b2',
                    'exploration:' + '9' * 20, 'asset:\u0661'):
            self.assertEqual((derived[ref]['found'], derived[ref]['record']), (False, None), ref)
        self.assertEqual(derived['commit:abc']['kind'], 'commit')
        self.assertEqual({x['id']: x for x in detail['proposals']}['G-B']['derived'], [])
        self.assertEqual(self.states(), before)  # read-only

    def test_roster_lists_planner_runs(self):
        self.add_goal('G')
        self.add_goal('BAD', objective='GARBAGE', paths=['bad'])
        self.cli('plan', '--goal', 'G', '--execute')
        self.cli('plan', '--goal', 'BAD', '--execute', code=1)
        agents = {a['key']: a for a in api.roster(self.home_dir, self.repo)['agents']}
        planner = agents['planner']
        self.assertEqual((planner['kind'], planner['model'], planner['status']), ('planner', 'fixture', 'idle'))
        self.assertEqual(planner['assigned'], ['BAD', 'G'])
        runs = {r['goal']: r for r in planner['runs']}
        self.assertEqual((runs['G']['run'], runs['G']['outcome'], runs['G']['error']), (1, 'ran', None))
        self.assertEqual(runs['G']['proposals'], ['G-A', 'G-B'])
        self.assertEqual((runs['BAD']['run'], runs['BAD']['outcome']), (1, 'failed'))
        self.assertIn('JSONDecodeError', runs['BAD']['error'])
        self.assertNotIn('planner', {a['key'] for a in api.roster(self.home_dir, self.repo)['agents'] if a['kind'] == 'builder'})


class TailTests(unittest.TestCase):
    """Review 4.8: the ticket-detail log tail reads a bounded slice, not the whole file."""

    def setUp(self):
        import tempfile
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_tail_matches_a_full_read_and_reads_a_bounded_slice(self):
        path = self.dir / 'big.log'
        text = ''.join(f'line {i} \u00e9\u4e2d\U0001f600\r\n' for i in range(20000))
        path.write_bytes(text.encode('utf-8'))
        self.assertEqual(api._tail(path), path.read_text(encoding='utf-8')[-api.TAIL:])
        reads = []
        real_open = Path.open

        def spy(self, *a, **kw):
            handle = real_open(self, *a, **kw)
            real_read = handle.read
            handle.read = lambda *ra: reads.append(len(data := real_read(*ra))) or data
            return handle
        with unittest.mock.patch.object(Path, 'open', spy):
            api._tail(path)
        self.assertEqual(reads, [4 * api.TAIL])

    def test_short_and_missing_files(self):
        path = self.dir / 'short.log'
        path.write_bytes(b'a\r\nb\rc')
        self.assertEqual(api._tail(path), 'a\nb\nc')
        self.assertIsNone(api._tail(self.dir / 'missing.log'))


if __name__ == '__main__':
    unittest.main()
