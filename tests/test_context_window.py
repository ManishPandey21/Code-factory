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


if __name__ == '__main__':
    unittest.main()
