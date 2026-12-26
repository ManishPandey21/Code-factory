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
    """Every field path in a response, with arrays merged: the part of its shape that is stable."""
    if isinstance(value, dict):
        out = {path}
        for key, item in value.items():
            # Maps keyed by data (ticket ids, lens names, file names) are one wildcard key.
            out |= layout(item, path + '.' + ('*' if key_is_data(path, key) else key))
        return out
    if isinstance(value, list):
        out = {path + '[]'}
        for item in value:
            out |= layout(item, path + '[]')
        return out
    return {path}


DATA_KEYED = ('.lenses', '.tails', '.facets.type', '.facets.actor', '.facets.ticket', '.wip', '.verdicts', '.details',
              '.commands', '.files', '.spec', '.record', '.goal')


def key_is_data(path, key):
    return path.endswith(DATA_KEYED)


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
                         f'{name}: the API layout differs from {path.name} (new fields, then missing ones). '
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
        con.close()
        responses = fetch(self.home_dir, self.repo, {
            'goal': 'goal?id=G', 'goal-graph': 'graph', 'goal-agents': 'agents', 'goal-queue': 'queue'})
        roots = [(self.home, '<TMP>'), (Path(self.home).resolve(), '<TMP>')]
        for name, value in responses.items():
            with self.subTest(name):
                self.check(name, normalise(value, roots))


if __name__ == '__main__':
    unittest.main()
