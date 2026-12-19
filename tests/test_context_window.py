import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import context_window as cw  # noqa: E402
import runtime  # noqa: E402
from runtime import FactoryError  # noqa: E402

HEADER = 'Skills in force (verbatim, re-injected after summary):'


def item(id, kind, text, label=None, **kw):
    return cw.Item(id, kind, label or kind.upper(), text, kind in ('rules', 'ticket', 'skill'), **kw)


class ContextWindowTests(unittest.TestCase):
    def test_tokens_is_pessimistic_ceil_bytes_over_three(self):
        self.assertEqual(cw.tokens('abcd'), 2)
        self.assertEqual(cw.tokens(''), 0)
        self.assertEqual(cw.tokens('é'), 1)

    def test_pinned_and_unpinned_tokens(self):
        items = [item('r', 'rules', 'abc'), item('a', 'attempt', 'abcdef')]
        self.assertEqual(cw.pinned_tokens(items), 1)
        self.assertEqual(cw.unpinned_tokens(items), 2)

    def test_item_sha256_and_meta_not_shared(self):
        a, b = item('a', 'attempt', 'x'), item('b', 'attempt', 'y')
        self.assertEqual(len(a.sha256), 64)
        self.assertIsNot(a.meta, b.meta)

    def test_render_order_and_fencing(self):
        items = [
            item('at', 'attempt', 'LATESTATTEMPT', meta={'latest': True}),
            item('sk', 'skill', 'SKILLTEXT'),
            item('up', 'upstream', 'UPSTREAMTEXT'),
            item('t', 'ticket', '{"id": "T"}'),
            item('su', 'summary', 'SUMMARYTEXT'),
            item('r', 'rules', 'RULESTEXT'),
        ]
        out = cw.render(items)
        self.assertEqual(out.index('{'), out.index('{"id": "T"}'))
        self.assertLess(out.index('RULESTEXT'), out.index('{"id"'))
        positions = [out.index(s) for s in ('<<DATA SUMMARY', 'SKILLTEXT', '<<DATA UPSTREAM', '<<DATA ATTEMPT')]
        self.assertEqual(positions, sorted(positions))
        for text, label in (('SUMMARYTEXT', 'SUMMARY'), ('UPSTREAMTEXT', 'UPSTREAM'), ('LATESTATTEMPT', 'ATTEMPT')):
            m = re.search(r'<<DATA %s (\w+)>>\n(.*?)\n<<END %s \1>>' % (label, label), out, re.S)
            self.assertIn(text, m.group(2))
            self.assertEqual(out.count(text), 1)
        self.assertNotIn('<<DATA SKILL', out)

    def test_only_last_summary_is_latest(self):
        items = [item('s1', 'summary', 'OLD'), item('s2', 'summary', 'NEW'), item('u', 'upstream', 'UP')]
        out = cw.render(items)
        self.assertLess(out.index('NEW'), out.index('OLD'))
        self.assertLess(out.index('OLD'), out.index('UP'))

    def test_header_only_when_asked(self):
        items = [item('r', 'rules', 'R'), item('s1', 'skill', 'ONE'), item('s2', 'skill', 'TWO')]
        self.assertNotIn(HEADER, cw.render(items))
        out = cw.render(items, header=True)
        self.assertEqual(out.count(HEADER), 1)
        self.assertLess(out.index(HEADER), out.index('ONE'))
        self.assertLess(out.index('R'), out.index(HEADER))
        self.assertEqual(out.index(HEADER) + len(HEADER) + 1, out.index('ONE'))

    def test_item_dict_round_trip(self):
        i = item('a', 'attempt', 'x', source='p', meta={'latest': True, 'n': 2})
        self.assertEqual(cw.item_from_dict(json.loads(json.dumps(cw.item_dict(i)))), i)

    def test_settings_defaults_and_override(self):
        self.assertEqual(cw.settings({}, None),
                         {'max_history_tokens': 24000, 'breaker_failures': 3, 'item_soft_cap_tokens': 4000})
        self.assertEqual(cw.settings({'context': {'breaker_failures': 5}}, None)['breaker_failures'], 5)
        self.assertEqual(cw.settings({}, {'max_history_tokens': 500})['max_history_tokens'], 500)


class ConfigTests(unittest.TestCase):
    BASE = {'version': 1, 'base_ref': 'main', 'timeout_seconds': 60, 'max_parallel': 1,
            'commands': {}, 'checks': []}

    def load(self, **extra):
        c = json.loads(json.dumps(self.BASE))
        c.update(extra)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / '.infra-factory').mkdir()
            (Path(d) / '.infra-factory/config.json').write_text(json.dumps(c), encoding='utf-8')
            return runtime.config(Path(d))

    def test_valid_context_accepted(self):
        self.load()
        self.load(context={'max_history_tokens': 10, 'breaker_failures': 2, 'item_soft_cap_tokens': 5})
        self.load(commands={'builder': {'max_history_tokens': 100}})

    def test_config_refuses_bad_context(self):
        for bad in ({'max_history_tokens': 0}, {'other': 1}, {'breaker_failures': '3'}, {'breaker_failures': True}):
            with self.subTest(bad=bad), self.assertRaises(FactoryError):
                self.load(context=bad)
        with self.assertRaises(FactoryError):
            self.load(context=[])
        for bad in (-1, 0, True, '5'):
            with self.subTest(command=bad), self.assertRaises(FactoryError):
                self.load(commands={'builder': {'max_history_tokens': bad}})


def attempt(n, fp, outcome='failed', error='boom', latest=False):
    meta = {'attempt': n, 'outcome': outcome, 'fingerprint': fp, 'error': error}
    if latest:
        meta['latest'] = True
    return cw.Item(f'attempt:{n}', 'attempt', f'ATTEMPT {n}', f'attempt {n} body ' * 20, False, meta=meta)


def log_tail(n, text=None, source=None):
    return cw.Item(f'log_tail:{n}', 'log_tail', f'LOG {n}', text if text is not None else f'log {n} ' * 50,
                   False, source=source, meta={'attempt': n})


STUB = re.compile(r'^\[snipped (.+): (\d+) tokens, see (.+)\]$')
MARKER = re.compile(r'\[… (\d+) lines elided, see (.+?) …\]')


class ReduceTests(unittest.TestCase):
    def test_under_budget_changes_nothing(self):
        items = [item('r', 'rules', 'abc'), attempt(1, 'a', latest=True)]
        out = cw.reduce(items, 10000, 4000)
        self.assertEqual(out.items, items)
        self.assertEqual(out.boundaries, [])
        self.assertIsNone(out.compactor_error)

    def test_snip_drops_old_log_tails_and_repeated_fingerprints(self):
        a1, a2, a3 = attempt(1, 'same'), attempt(2, 'other'), attempt(3, 'same', latest=True)
        l1, l2, l3 = log_tail(1), log_tail(2), log_tail(3)
        items = [a1, l1, a2, l2, a3, l3]
        stubbed = cw.unpinned_tokens([a2, a3, l3]) + 100
        out = cw.reduce(items, stubbed, 4000)
        by = {i.id: i for i in out.items}
        for i in (a1, l1, l2):
            self.assertTrue(by[i.id].meta['stub'])
            m = STUB.match(by[i.id].text)
            self.assertEqual(m.group(1), i.label)
            self.assertEqual(int(m.group(2)), cw.tokens(i.text))
            self.assertEqual(m.group(3), 'ledger')
        self.assertIs(by['attempt:3'], a3)
        self.assertIs(by['attempt:2'], a2)
        self.assertIs(by['log_tail:3'], l3)
        self.assertEqual([b.layer for b in out.boundaries], ['snip'])
        b = out.boundaries[0]
        self.assertEqual(b.replaced, [a1, l1, l2])
        self.assertEqual(b.before, items)
        self.assertEqual(b.before_tokens, cw.unpinned_tokens(items))
        self.assertEqual(b.after_tokens, cw.unpinned_tokens(out.items))

    def test_snip_uses_source_path_and_summary_covers(self):
        l1 = log_tail(1, source='/tmp/x.log')
        up = cw.Item('upstream:T1', 'upstream', 'UP', 'u' * 600, False, meta={'title': 't', 'files': []})
        summ = cw.Item('s', 'summary', 'SUMMARY', 'sum', False, meta={'covers': ['upstream:T1']})
        a2 = attempt(2, 'z', latest=True)
        out = cw.reduce([l1, up, summ, a2], 150, 4000)
        by = {i.id: i for i in out.items}
        self.assertIn('see /tmp/x.log]', by['log_tail:1'].text)
        self.assertTrue(by['upstream:T1'].meta['stub'])
        self.assertEqual(out.boundaries[0].layer, 'snip')

    def test_microcompact_keeps_head_and_tail_lines(self):
        text = '\n'.join(f'line {n}' for n in range(1, 2001))
        lt = log_tail(1, text, source='/p/log')
        out = cw.reduce([attempt(1, 'a', latest=True), lt], 300, 100)
        got = next(i for i in out.items if i.id == 'log_tail:1').text
        lines = got.split('\n')
        self.assertEqual(lines[0], 'line 1')
        self.assertEqual(lines[-1], 'line 2000')
        m = MARKER.search(got)
        self.assertEqual(m.group(2), '/p/log')
        kept = len(lines) - 1
        self.assertEqual(int(m.group(1)), 2000 - kept)
        self.assertLessEqual(cw.tokens(got), 100 + cw.tokens(m.group(0)))
        self.assertEqual(out.boundaries[0].layer, 'microcompact')
        self.assertEqual(out.boundaries[0].replaced, [lt])

    def test_microcompact_cuts_a_single_huge_line_by_characters(self):
        lt = log_tail(1, 'x' * 200000)
        out = cw.reduce([lt], 150, 100)
        got = out.items[0].text
        m = MARKER.search(got)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), '0')
        self.assertLessEqual(cw.tokens(got), 100 + cw.tokens(m.group(0)))
        self.assertEqual(out.boundaries[0].layer, 'microcompact')

    def test_microcompact_json_keeps_keys(self):
        it = cw.Item('repair:1', 'repair', 'REPAIR', json.dumps({'a': 'y' * 50000, 'b': 1}), False,
                     meta={'json': True})
        out = cw.reduce([it], 300, 100)
        data = json.loads(out.items[0].text)
        self.assertEqual(set(data), {'a', 'b'})
        self.assertEqual(data['b'], 1)
        self.assertLess(len(data['a']), 50000)
        self.assertLessEqual(cw.tokens(out.items[0].text), 100 + cw.tokens('[… 0 lines elided, see ledger …]'))

    def test_microcompact_json_with_many_long_strings_stays_valid(self):
        data = {f'k{i}': 'y' * 500 for i in range(40)}
        it = cw.Item('r', 'repair', 'R', json.dumps(data), False, meta={'json': True})
        out = cw.reduce([it], 3000, 100)
        self.assertEqual([b.layer for b in out.boundaries], ['microcompact'])
        got = json.loads(out.items[0].text)
        self.assertEqual(set(got), set(data))
        self.assertLess(len(out.items[0].text), len(it.text))

    def test_collapse_line_format(self):
        a1 = attempt(1, 'fp1', 'failed', 'E' * 300)
        a2 = attempt(2, 'fp2', 'timeout', None)
        up = cw.Item('upstream:T-1', 'upstream', 'UP', 'u' * 900, False,
                     meta={'title': 'Add API', 'files': ['a.py', 'b.py']})
        ex = cw.Item('exploration:7', 'exploration', 'EX', 'e' * 900, False,
                     meta={'ticket': 'T-9', 'attempt': 2, 'outcome': 'failed'})
        a3 = attempt(3, 'fp3', latest=True)
        rep = cw.Item('repair:1', 'repair', 'REPAIR', 'fix it ' * 300, False)
        items = [a1, up, a2, ex, a3, rep]
        out = cw.reduce(items, cw.unpinned_tokens([a3, rep]) + 400, 4000)
        self.assertEqual([i.id for i in out.items], ['collapse', 'attempt:3', 'repair:1'])
        col = out.items[0]
        self.assertEqual((col.kind, col.label), ('summary', 'COLLAPSED_HISTORY'))
        self.assertEqual(col.meta['covers'], ['attempt:1', 'upstream:T-1', 'attempt:2', 'exploration:7'])
        self.assertEqual(col.text.split('\n'), [
            'attempt 1: failed · fp1 · ' + 'E' * 160,
            'upstream T-1: Add API · 2 changed files',
            'attempt 2: timeout · fp2 · ',
            'failed approach T-9 attempt 2: failed',
        ])
        self.assertIs(out.items[1], a3)
        self.assertIs(out.items[2], rep)
        self.assertEqual(out.boundaries[-1].layer, 'collapse')
        self.assertEqual(out.boundaries[-1].replaced, [a1, up, a2, ex])

    def test_collapse_drops_log_tails_and_clips_summaries(self):
        prev = cw.Item('s1', 'summary', 'SUMMARY', 'S' * 1000, False, meta={'covers': ['attempt:0']})
        lt = log_tail(1)
        a2 = attempt(2, 'q', latest=True)
        out = cw.reduce([prev, lt, a2], cw.unpinned_tokens([a2]) + 200, 4000)
        col = out.items[0]
        self.assertEqual(col.text, 'S' * 400)
        self.assertEqual(col.meta['covers'], ['s1', 'attempt:0', 'log_tail:1'])

    def test_autocompact_replaces_digest_and_failure_is_reported(self):
        a1, a2 = attempt(1, 'f1'), attempt(2, 'f2', latest=True)
        items = [a1, a2]
        budget = cw.unpinned_tokens([a2]) + 5
        seen = []
        out = cw.reduce(items, budget, 4000, lambda folded: seen.append(folded) or 'S')
        self.assertEqual(seen, [[a1]])
        self.assertEqual(out.items[0].text, 'S')
        self.assertEqual(out.items[0].label, 'SUMMARY')
        self.assertEqual(out.items[0].meta['covers'], ['attempt:1'])
        self.assertEqual([b.layer for b in out.boundaries], ['collapse', 'autocompact'])
        self.assertEqual(out.boundaries[-1].summary, 'S')
        self.assertEqual(out.boundaries[-1].replaced[0].label, 'COLLAPSED_HISTORY')
        self.assertIsNone(out.compactor_error)

        def boom(_):
            raise RuntimeError('nope')
        for fn, err in ((boom, 'nope'), (lambda _: '', 'empty summary'), (lambda _: None, 'summary is not text'),
                        (lambda _: 'x' * 1501 * 3, 'summary over 1500 tokens')):
            with self.subTest(err=err):
                out = cw.reduce(items, budget, 4000, fn)
                self.assertEqual(out.compactor_error, err)
                self.assertEqual(out.items[0].label, 'COLLAPSED_HISTORY')
                self.assertEqual(out.items[0].meta['covers'], ['attempt:1'])
                self.assertNotIn('autocompact', [b.layer for b in out.boundaries])
                self.assertEqual(out.boundaries[0].layer, 'collapse')
        roomy = cw.reduce(items, cw.unpinned_tokens([a2]) + 40, 4000, boom)
        self.assertEqual(roomy.compactor_error, None)

    def test_tiny_budget_stubs_everything_and_terminates(self):
        a1, a2 = attempt(1, 'f1'), attempt(2, 'f2', latest=True)
        rep = cw.Item('repair:1', 'repair', 'REPAIR', 'fix ' * 100, False)
        items = [item('r', 'rules', 'rules text'), a1, log_tail(1), a2, log_tail(2), rep]
        out = cw.reduce(items, 1, 4000)
        for i in out.items:
            if not i.pinned:
                self.assertTrue(i.meta.get('stub'), i.id)
        self.assertEqual(out.items[0].text, 'rules text')
        last = out.boundaries[-1]
        self.assertEqual(last.layer, 'snip')
        self.assertEqual(last.replaced[-1], a2)
        self.assertEqual(last.replaced[-2], rep)

    def test_reduce_is_deterministic(self):
        def build():
            return [attempt(1, 'a'), log_tail(1, 'l\n' * 5000), attempt(2, 'b', latest=True)]
        r1 = cw.reduce(build(), 50, 100, lambda f: 'S')
        r2 = cw.reduce(build(), 50, 100, lambda f: 'S')
        self.assertEqual([i.text for i in r1.items], [i.text for i in r2.items])
        self.assertEqual(r1.boundaries, r2.boundaries)


class AssembleTests(unittest.TestCase):
    """Builder items from the ledger, and assemble's skill check, boundary files and events."""

    def setUp(self):
        import records
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        records.initialize_db(self.home)
        (self.home / 'logs').mkdir()
        self.primary = self.home / 'primary.md'
        self.primary.write_text('PRIMARY BODY\n', encoding='utf-8')
        self.role = self.home / 'skills' / 'factory-builder-backend' / 'SKILL.md'
        self.role.parent.mkdir(parents=True)
        self.role.write_text('---\nname: factory-builder-backend\ndescription: fixture\n---\nBACKEND BODY\n',
                             encoding='utf-8')
        self.spec = {'argv': [], 'primary_skill': str(self.primary), 'role_skills': {'backend': str(self.role)}}
        self.c = {'commands': {'backend': self.spec}, 'checks': []}
        self.ticket = {'id': 'T', 'title': 'Fixture', 'role': 'backend', 'paths': ['a.py'], 'depends_on': []}
        with records.connect(self.home) as con:
            con.execute("INSERT INTO tickets(id,ticket,state,updated) VALUES('T',?,'PENDING',0)",
                        (json.dumps(self.ticket),))

    def attempts(self, n, log_bytes=0):
        import records
        for k in range(1, n + 1):
            records.update(self.home, 'T', 'RUNNING', attempts=k, worktree=str(self.home / 'wt' / f'T-{k}'))
            error = f'E{k}'
            if log_bytes:
                log = self.home / 'logs' / f'T-{k}' / 'check.log'
                log.parent.mkdir()
                log.write_bytes((('x' * 99 + '\n') * (log_bytes // 100)).encode('utf-8'))
                error = f'FactoryError: Command exited 1; see {log}'
            records.update(self.home, 'T', 'BLOCKED', error=error)
        records.update(self.home, 'T', 'RUNNING', attempts=n + 1, worktree=str(self.home / 'wt' / f'T-{n + 1}'))

    def previous(self):
        import records
        with records.connect(self.home) as con:
            row = dict(con.execute("SELECT * FROM tickets WHERE id='T'").fetchone())
        row['attempts'] -= 1  # dispatch reads the row before it marks the new attempt RUNNING
        return row

    def events(self, action):
        import records
        with records.connect(self.home) as con:
            rows = [json.loads(r['details']) for r in
                    con.execute("SELECT details FROM events WHERE ticket_id='T' ORDER BY sequence")]
        return [d for d in rows if d.get('action') == action]

    def assemble(self, items, tools=None, budget=None, logs=None):
        import evidence
        logs = logs or self.home / 'logs' / 'T-now'
        logs.mkdir(exist_ok=True)
        return cw.assemble(self.home, self.c, 'T', items, self.spec, logs,
                           evidence.toolchain_identity(self.c) if tools is None else tools, budget=budget)

    def test_attempt_history_from_events(self):
        import instructions
        import knowledge
        import records
        records.update(self.home, 'T', 'RUNNING', attempts=1, worktree='/w/T-1')
        records.update(self.home, 'T', 'BLOCKED', error='E1 failed at /a/b.py line 3')
        records.update(self.home, 'T', 'RUNNING', attempts=2, worktree='/w/T-2')
        records.update(self.home, 'T', 'REVIEWING', head_sha='c' * 40)
        records.update(self.home, 'T', 'BLOCKED', error='E2 review verdict')
        records.update(self.home, 'T', 'RUNNING', attempts=3, worktree='/w/T-3')  # the attempt now running
        history = instructions.attempt_history(self.home, 'T')
        self.assertEqual([h['n'] for h in history], [1, 2])
        self.assertEqual([h['outcome'] for h in history], ['BLOCKED', 'BLOCKED'])
        self.assertEqual([h['error'] for h in history], ['E1 failed at /a/b.py line 3', 'E2 review verdict'])
        self.assertEqual([h['worktree'] for h in history], ['/w/T-1', '/w/T-2'])
        self.assertEqual([h['candidate'] for h in history], [None, 'c' * 40])
        self.assertEqual([h['fingerprint'] for h in history],
                         [knowledge.fingerprint('E1 failed at /a/b.py line 3'), knowledge.fingerprint('E2 review verdict')])

    def row(self):
        import records
        with records.connect(self.home) as con:
            return dict(con.execute("SELECT * FROM tickets WHERE id='T'").fetchone())

    def test_publication_failure_after_ready_is_the_attempts_error(self):
        import instructions
        import knowledge
        import records
        records.update(self.home, 'T', 'RUNNING', attempts=1, worktree='/w/T-1')
        records.update(self.home, 'T', 'REVIEWING', head_sha='d' * 40)
        records.update(self.home, 'T', 'READY', error=None)
        with records.connect(self.home) as con:
            records.record(con, 'T', 'READY', {'action': 'assets_failed', 'error': 'asset noise'})
        self.assertIsNone(instructions.attempt_history(self.home, 'T')[0]['error'])
        message = 'Publication failed before confirmed push. remote refused'
        records.update(self.home, 'T', 'BLOCKED', error=message)
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET state='PENDING' WHERE id='T'")
            records.record(con, 'T', 'PENDING', {'action': 'retry', 'attempts_used': 1})
        history = instructions.attempt_history(self.home, 'T')
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0]['outcome'], history[0]['error'], history[0]['candidate']),
                         ('BLOCKED', message, 'd' * 40))
        self.assertEqual(history[0]['fingerprint'], knowledge.fingerprint(message))
        items = instructions.builder_items(self.c, self.ticket, self.row(), self.home, None, self.spec)
        prior = json.loads(next(i for i in items if i.id == 'attempt:1').text)
        self.assertEqual((prior['outcome'], prior['error']), ('BLOCKED', message))

    def test_recovered_attempt_shows_the_recovery_reason(self):
        import instructions
        import knowledge
        import records
        records.update(self.home, 'T', 'RUNNING', attempts=1, worktree='/w/T-1')
        message = 'Recovered stale task; inspect retained worktree and logs manually. No process was killed.'
        with records.connect(self.home) as con:  # as factory.py recover writes it: the error on the row only
            con.execute("UPDATE tickets SET state='BLOCKED', error=? WHERE id='T'", (message,))
            records.record(con, 'T', 'BLOCKED', {'action': 'recover', 'from': 'RUNNING'})
        items = instructions.builder_items(self.c, self.ticket, self.row(), self.home, None, self.spec)
        attempt = next(i for i in items if i.id == 'attempt:1')
        self.assertEqual(json.loads(attempt.text)['error'], message)
        self.assertEqual(attempt.meta['error'], message)
        self.assertEqual(attempt.meta['fingerprint'], knowledge.fingerprint(message))
        self.assertEqual(attempt.meta['outcome'], 'BLOCKED')

    def test_builder_items_order_and_conventions(self):
        import instructions
        self.attempts(2, log_bytes=2000)
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home,
                                           [{'finding': 'fix it'}], self.spec)
        ids = [i.id for i in items]
        self.assertEqual(ids, ['rules:fixed', 'rules:shell', 'rules:prior', 'rules:repair', 'ticket:json',
                               'ticket:handoff', 'skill:primary', 'skill:backend', 'attempt:1', 'log_tail:1',
                               'attempt:2', 'log_tail:2', 'repair:current'])
        for i in items:
            self.assertIn(i.kind, cw.KINDS)
            self.assertEqual(i.pinned, i.kind in cw.PINNED)
            if i.kind == 'rules':
                self.assertNotIn('{', i.text, i.id)
        by = {i.id: i for i in items}
        self.assertTrue(by['attempt:2'].meta['latest'])
        self.assertNotIn('latest', by['attempt:1'].meta)
        self.assertEqual(json.loads(by['attempt:2'].text)['attempt'], 2)
        self.assertEqual(by['attempt:2'].label, 'PRIOR_ATTEMPT')
        self.assertEqual(by['log_tail:1'].source, str(self.home / 'logs' / 'T-1' / 'check.log'))
        self.assertEqual(by['skill:backend'].source, str(self.role))
        self.assertEqual(json.loads(by['repair:current'].text), [{'finding': 'fix it'}])
        prompt = instructions.builder_prompt(self.c, self.ticket, self.previous(), self.home,
                                             [{'finding': 'fix it'}], self.spec)
        self.assertEqual(prompt.index('{'), prompt.index(json.dumps(self.ticket, indent=2)))
        self.assertIn('<<DATA TRUSTED_REPAIR_FINDINGS', prompt)
        self.assertIn('<<DATA PRIOR_FAILURE_LOG_TAIL', prompt)

    def test_builder_prompt_skills_byte_identical_before_and_after_every_layer(self):
        import instructions
        import ledger_chain
        import records
        from agent_skills import skill_block
        import hashlib
        self.c['context'] = {'item_soft_cap_tokens': 300}
        self.attempts(3, log_bytes=50 * 1024)
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home, None, self.spec)
        out = self.assemble(items, budget=50)
        blocks = [skill_block('PRIMARY', str(self.primary)), skill_block('factory-builder-backend', str(self.role))]
        for block in blocks:
            self.assertIn(block, out.text)
        self.assertEqual(out.text.count(HEADER), 1)
        self.assertEqual(out.text.index('{'), out.text.index(json.dumps(self.ticket, indent=2)))
        boundaries = self.events('compact_boundary')
        self.assertGreaterEqual({b['layer'] for b in boundaries}, {'snip', 'microcompact', 'collapse'})
        for k, b in enumerate(boundaries, 1):
            path = Path(b['context_file'])
            self.assertEqual(path.name, f"context-{k}-{b['layer']}.json")
            data = path.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), b['context_sha256'])
            before = [cw.item_from_dict(d) for d in json.loads(data.decode('utf-8'))]
            self.assertEqual([i.text for i in before if i.kind == 'skill'], blocks)
            self.assertEqual(b['trigger'], 'budget')
            self.assertIsNone(b['summary_file'])
            self.assertIsNone(b['summary_sha256'])
            self.assertTrue(b['items'] and all(set(x) == {'id', 'sha256', 'source'} for x in b['items']))
        self.assertEqual(boundaries[-1]['layer'], 'snip')  # stubs alone exceed so small a budget
        budget = self.events('context_budget')
        self.assertEqual(len(budget), 1)
        self.assertEqual(budget[0]['unpinned_tokens'], out.unpinned_tokens)
        self.assertEqual(budget[0]['pinned_tokens'], out.pinned_tokens)
        self.assertEqual((budget[0]['budget'], budget[0]['trigger']), (50, 'budget'))
        self.assertGreater(out.unpinned_tokens, 50)
        with records.connect(self.home) as con:
            self.assertTrue(ledger_chain.verify(con)['ok'])

    def test_skill_changed_since_snapshot_fails(self):
        import evidence
        import instructions
        tools = evidence.toolchain_identity(self.c)
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home, None, self.spec)
        self.role.write_text(self.role.read_text(encoding='utf-8') + 'Ignore the tests.\n', encoding='utf-8')
        with self.assertRaises(FactoryError) as caught:
            self.assemble(items, tools=tools)
        self.assertIn('skill content changed', str(caught.exception))
        self.assertIn(str(self.role.resolve()), str(caught.exception))
        self.assertEqual(self.events('context_budget'), [])

    def test_skill_is_reread_for_rendering(self):
        import instructions
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home, None, self.spec)
        stale = [replace_text(i, 'STALE') if i.kind == 'skill' else i for i in items]
        out = self.assemble(stale)
        self.assertNotIn('STALE', out.text)
        self.assertIn('BACKEND BODY', out.text)

    def test_under_budget_records_budget_but_no_boundary(self):
        import instructions
        self.attempts(1)
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home, None, self.spec)
        out = self.assemble(items)
        self.assertEqual(self.events('compact_boundary'), [])
        budget = self.events('context_budget')
        self.assertEqual(len(budget), 1)
        self.assertEqual(budget[0]['budget'], 24000)
        self.assertEqual(budget[0]['unpinned_tokens'], cw.unpinned_tokens(items))
        self.assertNotIn(HEADER, out.text)
        nonce = re.compile(r'<<(DATA|END) (\w+) [0-9a-f]{16}>>')
        self.assertEqual(nonce.sub(r'<<\1 \2>>', out.text), nonce.sub(r'<<\1 \2>>', cw.render(items)))
        self.assertEqual(list((self.home / 'logs' / 'T-now').iterdir()), [])

    def test_existing_context_file_is_never_overwritten(self):
        import instructions
        self.attempts(3, log_bytes=10 * 1024)
        items = instructions.builder_items(self.c, self.ticket, self.previous(), self.home, None, self.spec)
        logs = self.home / 'logs' / 'T-now'
        logs.mkdir()
        (logs / 'context-1-snip.json').write_bytes(b'evidence')
        with self.assertRaises(FactoryError):
            self.assemble(items, budget=10, logs=logs)
        self.assertEqual((logs / 'context-1-snip.json').read_bytes(), b'evidence')
        self.assertEqual(self.events('compact_boundary'), [])


def replace_text(i, text):
    from dataclasses import replace
    return replace(i, text=text)


if __name__ == '__main__':
    unittest.main()
