"""The console's API fixtures are real responses, and stay in step with the API.

The console checks every API response at runtime (control-plane/lib/schemas.ts), and its tests
run those checks against the JSON in control-plane/lib/fixtures/api/. This module produces that
JSON from a real factory run, through the same loopback HTTP routes the console proxies to, and
fails when the API's field layout no longer matches the committed fixtures. Regenerate them with

    UPDATE_CONSOLE_FIXTURES=1 python -m unittest discover -s tests -p test_console_contract.py

and commit the result together with the matching change to lib/types.ts and lib/schemas.ts.
"""
import http.client
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))   # the test modules it borrows from
from ledger_view import server  # noqa: E402
import test_control_plane_api  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / 'control-plane' / 'lib' / 'fixtures' / 'api'
UPDATE = os.environ.get('UPDATE_CONSOLE_FIXTURES') == '1'


def fetch(home, repo, paths):
    httpd = server(home, 0, repo=repo)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        out = {}
        for name, path in paths.items():
            con = http.client.HTTPConnection('127.0.0.1', httpd.server_port, timeout=30)
            con.request('GET', '/api/' + path, headers={'Host': f'127.0.0.1:{httpd.server_port}'})
            response = con.getresponse()
            body = response.read()
            if response.status != 200:
                raise AssertionError(f'{path}: HTTP {response.status} {body[:300]!r}')
            out[name] = json.loads(body)
        return out
    finally:
        httpd.shutdown()
        httpd.server_close()


def layout(value, path='$'):
    """Every field path in a response with the JSON types seen there, arrays merged across items.

    Maps keyed by data (ticket ids, lens names, log file names) become one `*` key, and
    free-form payloads are not entered: their contents are whatever was recorded."""
    kind = 'null' if value is None else {dict: 'object', list: 'array', str: 'string', bool: 'boolean',
                                         int: 'number', float: 'number'}[type(value)]
    out = {(path, kind)}
    if path in OPAQUE:
        return out
    if isinstance(value, dict):
        for key, item in value.items():
            out |= layout(item, path + '.' + ('*' if path in DATA_KEYED else key))
    elif isinstance(value, list):
        for item in value:
            out |= layout(item, path + '[]')
    return out


# Objects whose keys are data, by exact path.
DATA_KEYED = {'$.commands', '$.proposals[].commands', '$.wip', '$.nodes[].verdicts', '$.runs[].files', '$.logs.tails',
              '$.review.lenses', '$.facets.actor', '$.facets.ticket', '$.facets.type', '$.controller[].last_event.states'}
# Free-form payloads, typed as `unknown` or `Record<string, unknown>` in lib/types.ts.
OPAQUE = {'$.details', '$.events[].details', '$.ticket.spec', '$.proposals[].ticket', '$.proposals[].derived_from',
          '$.proposals[].derived[].record', '$.review.lenses.*.findings', '$.review.lenses.*.acceptance_tests'}


def normalise(value, roots):
    """Replace this run's temporary folders, so the fixtures do not change with every run."""
    text = json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False)
    for root, label in roots:
        text = text.replace(json.dumps(str(root))[1:-1], label)
    return shorten(json.loads(text))


def shorten(value):
    """Cut long text (patches, log tails, prompts): the fixtures keep shapes, not content."""
    if isinstance(value, str):
        return value if len(value) <= 300 else value[:300] + '...'
    if isinstance(value, list):
        return [shorten(x) for x in value]
    if isinstance(value, dict):
        return {k: shorten(v) for k, v in value.items()}
    return value


def borrow(source):
    """A class decorator: take the fixture helpers (not the tests) of an existing test class."""
    def wrap(cls):
        for name, value in vars(source).items():
            if not name.startswith(('test', '__')) and name not in vars(cls):
                setattr(cls, name, value)
        return cls
    return wrap


class ConsoleContract(unittest.TestCase):
    def check(self, name, value):
        path = FIXTURES / (name + '.json')
        if UPDATE:
            FIXTURES.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
            return
        self.assertTrue(path.is_file(), f'{path.name} is missing; regenerate the fixtures (see this module)')
        committed = json.loads(path.read_text(encoding='utf-8'))
        fresh, kept = layout(value), layout(committed)
        self.assertEqual((sorted(fresh - kept), sorted(kept - fresh)), ([], []),
                         f'{name}: the API layout differs from {path.name} (new field types, then missing ones). '
                         'Update lib/types.ts and lib/schemas.ts, then regenerate the fixtures (see this module).')


@borrow(test_control_plane_api.ControlPlaneApi)
class TicketResponses(ConsoleContract):
    def test_ticket_endpoints(self):
        self.build()
        first = fetch(self.home_dir, self.repo, {'runs': 'runs'})['runs']['runs'][0]
        responses = fetch(self.home_dir, self.repo, {
            'queue': 'queue', 'ticket-awaiting-human': 'ticket?id=A', 'ticket-ready': 'ticket?id=B',
            'ticket-blocked': 'ticket?id=C', 'ticket-pending': 'ticket?id=D', 'snapshot': 'snapshot?limit=1',
            'graph': 'graph', 'floor': 'floor?window=86400', 'audit': 'audit?limit=100', 'audit-event': 'audit?sequence=1',
            'worktrees': 'worktrees', 'agents': 'agents', 'runs': 'runs',
            'run-log': f"run-log?dir={first['directory']}&run={first['prefix']}&kind=log",
        })
        roots = [(self.home, '<TMP>'), (Path(self.home).resolve(), '<TMP>')]
        for name, value in responses.items():
            with self.subTest(name):
                self.check(name, normalise(value, roots))


@borrow(test_control_plane_api.GoalConsole)
class GoalResponses(ConsoleContract):
    def test_goal_endpoints(self):
        self.add('X')
        self.add_goal('G')
        self.cli('plan', '--goal', 'G', '--execute')
        self.cli('proposal', 'approve', '--id', 'G-A', '--reviewer', 'ann', '--note', 'first step')
        con = sqlite3.connect(self.home_dir / 'ledger.sqlite3')
        with con:
            asset = con.execute("INSERT INTO assets(goal_id,ticket_id,head_sha,kind,name,path,source,status,at) "
                                "VALUES('G','X','abc','symbol','price','pricing/core.py','ast','merged',1)").lastrowid
            tried = con.execute("INSERT INTO exploration(goal_id,ticket_id,attempt,head_sha,outcome,verdict,"
                                "fingerprint,summary,at) VALUES('G','X',2,'abc','BLOCKED','CHANGES_REQUIRED','fp1',"
                                "'rounding failed',1)").lastrowid
            refs = [f'asset:{asset}', f'exploration:{tried}', 'ticket:X', 'asset:999']
            con.execute("UPDATE proposals SET derived_from=? WHERE id='G-B'", (json.dumps(refs),))
            # INVALID proposals keep what the planner wrote: an incomplete ticket, or not an object at all.
            columns = [r[1] for r in con.execute('PRAGMA table_info(proposals)')]
            row = dict(zip(columns, con.execute("SELECT * FROM proposals WHERE id='G-B'").fetchone()))
            for pid, ticket, derived in (('G-X1', {'title': 'half a ticket', 'acceptance': 'not a list'}, [1, None]),
                                         ('G-X2', 'garbled planner text', [])):
                con.execute(f"INSERT INTO proposals({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
                            [{**row, 'id': pid, 'state': 'INVALID', 'ticket_json': json.dumps(ticket),
                              'derived_from': json.dumps(derived), 'reason': 'invalid ticket'}[c] for c in columns])
        con.close()
        responses = fetch(self.home_dir, self.repo, {
            'goal': 'goal?id=G', 'goal-graph': 'graph', 'goal-agents': 'agents', 'goal-queue': 'queue'})
        roots = [(self.home, '<TMP>'), (Path(self.home).resolve(), '<TMP>')]
        for name, value in responses.items():
            with self.subTest(name):
                self.check(name, normalise(value, roots))


class RunSummaries(unittest.TestCase):
    def test_a_result_file_with_odd_values_reports_only_text(self):
        from api.runs import _result_summary
        self.assertEqual(_result_summary('review', {'verdict': 3, 'findings': 5}), (None, 'no verdict'))
        self.assertEqual(_result_summary('risk', {'level': ['high']}), (None, 'risk None'))
        self.assertEqual(_result_summary('review', {'verdict': 'PASS', 'findings': []}), ('PASS', 'PASS'))


if __name__ == '__main__':
    unittest.main()
