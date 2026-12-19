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


if __name__ == '__main__':
    unittest.main()
