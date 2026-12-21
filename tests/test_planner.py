"""Planner runs, proposal checks, eligibility and the planner's pinned skill."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_skills  # noqa: E402
import goals  # noqa: E402
import planner  # noqa: E402
import records  # noqa: E402
from evidence import toolchain_identity  # noqa: E402
from runtime import config_hash, locations, worktree_root  # noqa: E402
from skill_inventory import skill_files  # noqa: E402
import test_factory  # noqa: E402

SPEC = {'ui': {'not_applicable': 'No UI.'}, 'api': {'impact': 'New function', 'acceptance': ['Exported']},
        'data': {'not_applicable': 'No data.'}, 'cross_cutting': {'not_applicable': 'None.'}}


def ticket(tid, paths, goal='G', title=None, depends_on=(), supersedes=None):
    t = {'id': tid, 'title': title or f'Build {tid}', 'description': 'Fixture', 'acceptance': ['Works'],
         'paths': list(paths), 'depends_on': list(depends_on), 'role': 'backend', 'goal': goal, 'spec': SPEC}
    if supersedes is not None:
        t['supersedes'] = supersedes
    return t


def proposal(t, rationale='Needed next'):
    return {'ticket': t, 'rationale': rationale, 'derived_from': []}


class PlannerUnitTests(unittest.TestCase):
    """check_proposals, goal_digest and eligible against a bare ledger."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        records.initialize_db(self.home)
        self.goal = goals.validate_goal({'id': 'G', 'objective': 'Fixture', 'acceptance': ['Done'],
                                         'paths': ['src'], 'max_tickets': 4})
        with records.connect(self.home) as con:
            goals.add_goal(con, self.goal)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, t, state=None):
        with records.connect(self.home) as con:
            records.add_ticket(con, {}, records.validate_ticket(t))
            if state:
                con.execute('UPDATE tickets SET state=? WHERE id=?', (state, t['id']))

    def check(self, *proposals):
        with records.connect(self.home) as con:
            return planner.check_proposals(con, self.goal, {'goal': 'G', 'proposals': list(proposals)})

    def stored(self):
        with records.connect(self.home) as con:
            return {r['id']: dict(r) for r in con.execute('SELECT * FROM proposals')}

    def test_outside_scope_and_duplicate_and_budget_are_invalid_with_reason(self):
        self.goal['max_tickets'] = 3
        self.add(ticket('G-1', ['src/one.py'], title='Existing  Thing'))
        self.add(ticket('G-R', ['src/r.py'], title='Rejected'), state='REJECTED')
        with records.connect(self.home) as con:
            con.execute("INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,created) "
                        "VALUES('G-OLD','G',0,?,'r','[]','REJECTED',0)",
                        (json.dumps(ticket('G-OLD', ['src/old.py'], title='Old idea')),))
        valid, invalid = self.check(
            proposal(ticket('G-OUT', ['lib/x.py'])),
            proposal(ticket('G-OTHER', ['src/o.py'], goal='H')),
            proposal(ticket('G-DUP', ['src/one.py'], title='existing thing')),
            proposal(ticket('G-REJ', ['src/old.py'], title='OLD   idea')),
            proposal(ticket('G-DEP', ['src/d.py'], depends_on=['NOPE'])),
            proposal(ticket('G-SUP', ['src/s.py'], supersedes=['G-1'])),
            proposal(ticket('G-ONREJ', ['src/x.py'], depends_on=['G-R'])),
            proposal({'id': 'G-BAD', 'title': 'no fields'}),
            proposal(ticket('G-OK1', ['src/a.py'])),
            proposal(ticket('G-OK2', ['src/b.py'])),
            proposal(ticket('G-OVER', ['src/c.py'])),
        )
        reasons = {p['id']: p['reason'] for p in invalid}
        # G-1 and the REJECTED G-R both use a slot of max_tickets 3, so only G-OK1 fits.
        self.assertEqual([p['id'] for p in valid], ['G-OK1'])
        self.assertIn('outside', reasons['G-OUT'])
        self.assertIn('goal', reasons['G-OTHER'])
        self.assertIn('Duplicate of ticket G-1', reasons['G-DUP'])
        self.assertIn('Duplicate of proposal G-OLD', reasons['G-REJ'])
        self.assertIn('NOPE', reasons['G-DEP'])
        self.assertIn('BLOCKED or REJECTED', reasons['G-SUP'])
        self.assertEqual(reasons['G-ONREJ'], 'depends on rejected ticket G-R')
        self.assertTrue(reasons['G-BAD'])
        self.assertIn('max_tickets', reasons['G-OK2'])
        self.assertIn('max_tickets', reasons['G-OVER'])
        rows = self.stored()
        for pid, reason in reasons.items():
            self.assertEqual((rows[pid]['state'], rows[pid]['reason']), ('INVALID', reason))
        self.assertEqual(rows['G-OK1']['state'], 'PROPOSED')
        with records.connect(self.home) as con:
            events = {r['ticket_id'] for r in con.execute("SELECT ticket_id FROM events WHERE ticket_id LIKE 'proposal:%'")}
        self.assertEqual(events, {'proposal:' + p for p in rows if p != 'G-OLD'})

    def test_supersedes_blocked_ticket_of_goal_and_same_title_is_not_a_duplicate(self):
        self.add(ticket('G-1', ['src/one.py'], title='Thing'), state='BLOCKED')
        valid, invalid = self.check(proposal(ticket('G-2', ['src/one.py'], title='Thing', supersedes=['G-1'])))
        self.assertEqual(([p['id'] for p in valid], invalid), (['G-2'], []))

    def test_proposal_that_approval_would_refuse_is_invalid(self):
        self.goal['max_tickets'] = 8
        self.add(ticket('G-SPENT', ['src/spent.py'], title='Spent'), state='BLOCKED')
        self.add(ticket('G-HELD', ['src/held.py'], title='Held'), state='BLOCKED')
        self.add(ticket('G-TRIED', ['src/tried.py'], title='Tried'), state='BLOCKED')
        import ticket_controls
        with records.connect(self.home) as con:
            con.execute("UPDATE tickets SET attempts=3 WHERE id='G-SPENT'")
            con.execute("UPDATE tickets SET attempts=1 WHERE id='G-TRIED'")
            ticket_controls.change_control(con, 'G-HELD', 0, 'owner hold')
        valid, invalid = self.check(
            proposal(ticket('G-1', ['src/spent.py'], title='Retry spent', supersedes=['G-SPENT'])),
            proposal(ticket('G-2', ['src/held.py'], title='Retry held', supersedes=['G-HELD'])),
            proposal(ticket('G-3', ['src/tried.py'], title='Other title, same paths')),
            proposal(ticket('G-4', ['src/tried.py'], title='Retry tried', supersedes=['G-TRIED'])))
        reasons = {p['id']: p['reason'] for p in invalid}
        self.assertEqual([p['id'] for p in valid], ['G-4'])
        self.assertIn('needs re-scoping by a person', reasons['G-1'])
        self.assertIn('G-HELD is held', reasons['G-2'])
        self.assertIn('declare "supersedes": ["G-TRIED"]', reasons['G-3'])

    def test_dependency_on_invalid_sibling_or_cycle_is_invalid(self):
        valid, invalid = self.check(
            proposal(ticket('G-A', ['lib/a.py'])),
            proposal(ticket('G-B', ['src/b.py'], depends_on=['G-A'])),
            proposal(ticket('G-C', ['src/c.py'], depends_on=['G-D'])),
            proposal(ticket('G-D', ['src/d.py'], depends_on=['G-C'])))
        reasons = {p['id']: p['reason'] for p in invalid}
        self.assertEqual(valid, [])
        self.assertIn('G-A', reasons['G-B'])
        self.assertIn('cycle', reasons['G-C'])

    def test_id_collision_renamed_and_siblings_rewritten(self):
        self.add(ticket('G-A', ['src/existing.py'], title='Existing'))
        valid, invalid = self.check(
            proposal(ticket('G-A', ['src/a.py'], title='New A')),
            proposal(ticket('G-B', ['src/b.py'], depends_on=['G-A'])),
            proposal(ticket('G-B', ['src/b2.py'], title='Second B', depends_on=['G-B'])))
        self.assertEqual(invalid, [])
        self.assertEqual([(p['id'], p.get('renamed_from')) for p in valid],
                         [('G-P1', 'G-A'), ('G-B', None), ('G-P2', 'G-B')])
        rows = self.stored()
        self.assertEqual(json.loads(rows['G-P1']['ticket_json'])['id'], 'G-P1')
        self.assertEqual(json.loads(rows['G-B']['ticket_json'])['depends_on'], ['G-P1'])

    def goal_events(self):
        with records.connect(self.home) as con:
            return [json.loads(r['details']) for r in con.execute(
                "SELECT details FROM events WHERE ticket_id='goal:G' ORDER BY sequence")]

    def test_renames_are_logged_once_per_run_with_the_full_mapping(self):
        self.add(ticket('G-A', ['src/existing.py'], title='Existing'))
        self.add(ticket('G-C', ['src/existing_c.py'], title='Existing C'))
        self.check(
            proposal(ticket('G-A', ['src/a.py'], title='New A')),
            proposal(ticket('G-B', ['src/b.py'], depends_on=['G-A', 'G-C'])),
            proposal(ticket('G-C', ['src/c.py'], title='New C', depends_on=['G-A'])),
            proposal(ticket('G-B', ['src/b2.py'], title='Second B')))
        [logged] = [e for e in self.goal_events() if e.get('action') == 'proposal_ids']
        self.assertEqual(logged['mapping'], {'G-A': 'G-P1', 'G-C': 'G-P2'})
        self.assertEqual(logged['renamed'], [{'index': 0, 'proposed': 'G-A', 'assigned': 'G-P1'},
                                             {'index': 2, 'proposed': 'G-C', 'assigned': 'G-P2'},
                                             {'index': 3, 'proposed': 'G-B', 'assigned': 'G-P3'}])
        self.assertEqual(logged['run'], 0)
        rows = self.stored()
        self.assertEqual(json.loads(rows['G-B']['ticket_json'])['depends_on'], ['G-P1', 'G-P2'])
        self.check(proposal(ticket('G-N', ['src/n.py'], title='Nothing renamed')))
        self.assertEqual(len([e for e in self.goal_events() if e.get('action') == 'proposal_ids']), 1)

    def test_id_assignment_is_deterministic(self):
        script = (
            'import json, sys; sys.path.insert(0, sys.argv[1]); import planner\n'
            'entries = json.loads(sys.argv[2]); taken = set(json.loads(sys.argv[3]))\n'
            'items, renames = planner._assign_ids("G", entries, taken)\n'
            'print(json.dumps([[[i["id"], i["renamed_from"], i["ticket"]] for i in items], renames], sort_keys=True))\n')
        entries = [proposal(ticket(tid, [f'src/{n}.py'], title=f'T{n}', depends_on=deps))
                   for n, (tid, deps) in enumerate([('G-A', []), ('G-B', ['G-A', 'G-C']), ('G-C', ['G-A']),
                                                    ('G-B', ['G-B']), ('bad id', []), ('G-P1', ['G-A'])])]
        outputs = set()
        for seed, taken in (('0', ['G-A', 'G-C', 'G-P2']), ('1', ['G-P2', 'G-C', 'G-A']), ('77', ['G-C', 'G-P2', 'G-A'])):
            p = subprocess.run([sys.executable, '-c', script, str(ROOT), json.dumps(entries), json.dumps(taken)],
                               capture_output=True, text=True, encoding='utf-8', env={**os.environ, 'PYTHONHASHSEED': seed})
            self.assertEqual(p.returncode, 0, p.stderr)
            outputs.add(p.stdout)
        self.assertEqual(len(outputs), 1)
        rows, renames = json.loads(outputs.pop())
        ids = [row[0] for row in rows]
        self.assertEqual(renames, {'G-A': 'G-P3', 'G-C': 'G-P4'})
        self.assertEqual(rows[1][2]['depends_on'], ['G-P3', 'G-P4'])
        self.assertEqual(rows[5][2]['depends_on'], ['G-P3'])
        self.assertEqual(ids, ['G-P3', 'G-B', 'G-P4', 'G-P5', 'G-P6', 'G-P1'])

    def test_invalid_proposals_do_not_change_digest(self):
        with records.connect(self.home) as con:
            before = planner.goal_digest(con, 'G')
        self.check(proposal(ticket('G-OUT', ['lib/x.py'])))
        with records.connect(self.home) as con:
            self.assertEqual(planner.goal_digest(con, 'G'), before)
        self.check(proposal(ticket('G-IN', ['src/x.py'])))
        with records.connect(self.home) as con:
            self.assertNotEqual(planner.goal_digest(con, 'G'), before)

    def test_not_eligible_when_digest_unchanged_or_pending_or_budget_spent(self):
        with records.connect(self.home) as con:
            self.assertIsNone(planner.eligible(con, 'G'))
            con.execute('UPDATE goals SET last_digest=? WHERE id=?', (planner.goal_digest(con, 'G'), 'G'))
            self.assertIn('changed', planner.eligible(con, 'G'))
            con.execute("UPDATE goals SET last_digest='old'")
            self.assertIsNone(planner.eligible(con, 'G'))
            con.execute('UPDATE goals SET planner_runs=?', (self.goal['max_planner_runs'],))
            self.assertIn('budget', planner.eligible(con, 'G'))
            con.execute('UPDATE goals SET planner_runs=0')
            self.assertIn('Unknown goal', planner.eligible(con, 'NOPE'))
        self.check(proposal(ticket('G-IN', ['src/x.py'])))
        with records.connect(self.home) as con:
            self.assertIn('G-IN', planner.eligible(con, 'G'))
            con.execute("UPDATE proposals SET state='REJECTED'")
            self.assertIsNone(planner.eligible(con, 'G'))
            goals.set_goal_state(con, 'G', 'ABANDONED', 'Ann', 'stop')
            self.assertIn('ABANDONED', planner.eligible(con, 'G'))

    def test_approved_work_that_can_still_run_keeps_planner_asleep(self):
        self.add(ticket('G-1', ['src/one.py']))
        self.add(ticket('G-2', ['src/two.py'], depends_on=['G-1']))
        with records.connect(self.home) as con:
            self.assertEqual(planner.eligible(con, 'G'), 'approved work not yet run: G-1, G-2')
            con.execute("UPDATE tickets SET state='READY' WHERE id='G-1'")
            # G-2 waits on G-1, which is verified and waits for a merge: a run now could only say "not yet".
            self.assertEqual(planner.eligible(con, 'G'), 'approved work not yet run: G-2')
            con.execute("UPDATE tickets SET state='BLOCKED' WHERE id='G-1'")
            # G-2 is stuck behind a BLOCKED ticket: the planner may supersede it.
            self.assertIsNone(planner.eligible(con, 'G'))
            con.execute("UPDATE tickets SET state='MERGED' WHERE id='G-1'")
            self.assertEqual(planner.eligible(con, 'G'), 'approved work not yet run: G-2')
            import ticket_controls
            ticket_controls.change_control(con, 'G-2', 0, 'owner hold')
            self.assertIsNone(planner.eligible(con, 'G'))

    def test_work_in_flight_blocks_planner_and_does_not_change_digest(self):
        self.add(ticket('G-1', ['src/one.py']))
        with records.connect(self.home) as con:
            pending = planner.goal_digest(con, 'G')
            con.execute("UPDATE tickets SET state='RUNNING'")
            self.assertEqual(planner.goal_digest(con, 'G'), pending)
            self.assertEqual(planner.eligible(con, 'G'), 'goal work in flight: G-1')
            con.execute("UPDATE tickets SET state='REVIEWING'")
            self.assertEqual(planner.goal_digest(con, 'G'), pending)
            self.assertEqual(planner.eligible(con, 'G'), 'goal work in flight: G-1')
            con.execute("UPDATE tickets SET state='READY'")
            self.assertNotEqual(planner.goal_digest(con, 'G'), pending)
            self.assertIsNone(planner.eligible(con, 'G'))

    def foreign(self, tid, paths, state):
        t = ticket(tid, paths)
        del t['goal']
        self.add(t, state=state)

    def test_context_shows_open_tickets_outside_the_goal_that_touch_its_paths(self):
        self.foreign('X-1', ['src/receipt.py'], 'READY')
        self.foreign('X-2', ['src'], 'PENDING')
        self.foreign('X-3', ['lib/other.py'], 'READY')
        self.foreign('X-4', ['src/old.py'], 'MERGED')
        self.foreign('X-5', ['src/gone.py'], 'REJECTED')
        self.add(ticket('G-1', ['src/mine.py']))
        with records.connect(self.home) as con:
            context = planner.planner_context(con, 'G')
        self.assertEqual([r['id'] for r in context['overlapping']], ['X-1', 'X-2'])
        self.assertEqual(context['overlapping'][0],
                         {'id': 'X-1', 'title': 'Build X-1', 'state': 'READY', 'paths': ['src/receipt.py'], 'goal': None})
        self.assertNotIn('G-1', [r['id'] for r in context['overlapping']])
        text = planner.records_text(context)
        self.assertIn('"overlapping": [', text)
        self.assertIn('X-1', text)
        prompt = planner.planner_prompt(self.goal, context)
        self.assertIn('overlapping', prompt.split('GOAL_RECORDS')[0])

    def test_proposal_may_depend_on_an_overlapping_open_ticket_only(self):
        self.foreign('X-1', ['src/receipt.py'], 'READY')
        self.foreign('X-3', ['lib/other.py'], 'READY')
        valid, invalid = self.check(
            proposal(ticket('G-A', ['src/receipt_total.py'], depends_on=['X-1'])),
            proposal(ticket('G-B', ['src/b.py'], depends_on=['X-3'])))
        self.assertEqual([v['id'] for v in valid], ['G-A'])
        self.assertEqual(invalid[0]['id'], 'G-B')
        self.assertIn('depends_on X-3', invalid[0]['reason'])
        with records.connect(self.home) as con:
            planner.approve_proposal(con, {}, 'G-A', 'owner', 'Waits on X-1')
            row = con.execute("SELECT state, ticket FROM tickets WHERE id='G-A'").fetchone()
        self.assertEqual(row['state'], 'PENDING')
        self.assertEqual(json.loads(row['ticket'])['depends_on'], ['X-1'])

    def test_many_assets_never_push_out_tickets_notes_or_decisions(self):
        for i in range(4):
            self.add(ticket(f'G-{i}', [f'src/t{i}.py'], title=f'Ticket number {i}'), state='MERGED')
        with records.connect(self.home) as con:
            con.executemany("INSERT INTO assets(goal_id,ticket_id,head_sha,kind,name,path,source,status,at) "
                            "VALUES('G',?,?,'symbol',?,?,'controller',?,0)",
                            [(f'G-{i % 4}', 'a' * 40, f'function_with_a_long_name_{i}', f'src/package/module_{i}.py',
                              'merged' if i % 2 else 'candidate') for i in range(300)])
            for i in range(40):
                con.execute("INSERT INTO exploration(goal_id,ticket_id,attempt,outcome,fingerprint,summary,at) "
                            "VALUES('G','G-0',?,'BLOCKED','f',?,0)", (i, 'failure summary ' * 18))
            con.execute("INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,decided_by,note,created) "
                        "VALUES('G-OLD','G',1,?,'r','[]','REJECTED','human:ann','OWNER-REJECTION-NOTE',0)",
                        (json.dumps(ticket('G-OLD', ['src/old.py'])),))
            con.execute("INSERT INTO proposals(id,goal_id,run,ticket_json,rationale,derived_from,state,reason,created) "
                        "VALUES('G-BAD','G',1,'{}','r','[]','INVALID','INVALID-REASON-TEXT',0)")
            records.record(con, records.subject('goal', 'G'), 'OPEN',
                           {'action': 'reopen', 'reviewer': 'ann', 'note': 'OWNER-REOPEN-NOTE'})
            prompt = planner.planner_prompt(self.goal, planner.planner_context(con, 'G'))
        for text in ('G-0', 'G-1', 'G-2', 'G-3', 'Ticket number 3', 'OWNER-REJECTION-NOTE', 'INVALID-REASON-TEXT',
                     'OWNER-REOPEN-NOTE', '[truncated] ', 'of 300 assets not shown', '"assets_not_shown"'):
            self.assertIn(text, prompt)
        records_text = prompt[prompt.index('{', prompt.index('<<DATA GOAL_RECORDS ')):]
        shown = json.JSONDecoder().raw_decode(records_text)[0]
        self.assertEqual([t['id'] for t in shown['tickets']], ['G-0', 'G-1', 'G-2', 'G-3'])
        self.assertEqual(shown['assets'][0]['status'], 'merged')  # merged rows before candidates
        self.assertEqual(shown['exploration'][0]['attempt'], 39)  # newest first
        self.assertLess(len(prompt.encode('utf-8')), planner.MAX_CONTEXT_BYTES + 8 * 1024)

    def test_prompt_puts_goal_json_first_and_fences_and_caps_text(self):
        goal = dict(self.goal, objective='O' * 5000 + ' END-OF-OBJECTIVE', acceptance=['A' * 3000])
        context = {'tickets': [{'id': 'X', 'title': 'x' * 60000, 'state': 'PENDING'}]}
        prompt = planner.planner_prompt(goal, context)
        start = prompt.index('{')
        decoded = json.JSONDecoder().raw_decode(prompt[start:])[0]
        self.assertEqual(decoded['id'], 'G')
        self.assertEqual(len(decoded['objective']), 2000)
        self.assertEqual(len(decoded['acceptance'][0]), 2000)
        self.assertNotIn('END-OF-OBJECTIVE', prompt)
        self.assertIn('<<DATA GOAL ', prompt[:start])
        self.assertIn('[truncated]', prompt)
        self.assertLess(len(prompt.encode('utf-8')), 70 * 1024)


class ReadResultTests(unittest.TestCase):
    """The 64 KB limit applies to the compact answer, not to the bridge's indented, ASCII-escaped copy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'planner-result.json'

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def answer(compact_bytes, text='x'):
        entries, result = [], {'goal': 'G', 'proposals': [], 'complete': False, 'complete_rationale': None}
        while len(json.dumps(result, separators=(',', ':'), ensure_ascii=False).encode('utf-8')) < compact_bytes - 600:
            entries.append(proposal(ticket(f'G-{len(entries)}', ['src/a.py'], title=text * 200), rationale=text * 100))
            result['proposals'] = entries
        return result

    def test_bridge_rewritten_answer_within_64kb_is_read(self):
        for text in ('x', 'é'):
            with self.subTest(text=text):
                result = self.answer(60 * 1024, text)
                # agent_bridge.py writes the parsed answer back with indent=2 and ASCII escapes.
                self.path.write_text(json.dumps(result, indent=2), encoding='utf-8')
                self.assertGreater(self.path.stat().st_size, planner.MAX_RESULT_BYTES)
                self.assertEqual(planner.read_result(self.path), result)

    def test_compact_answer_over_64kb_is_refused(self):
        result = self.answer(70 * 1024)
        self.path.write_text(json.dumps(result, separators=(',', ':')), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'larger than 65536 bytes'):
            planner.read_result(self.path)
        self.path.write_text(' ' * (4 * planner.MAX_RESULT_BYTES) + '{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'file is larger'):
            planner.read_result(self.path)


class PromptFileTests(unittest.TestCase):
    def test_prompt_file_holds_the_exact_hashed_bytes_even_where_text_mode_writes_crlf(self):
        import runtime
        real = Path.write_text

        def windows_write_text(path, data, encoding=None, errors=None, newline=None):
            # What text mode does on Windows: newline=None turns every "\n" into os.linesep ("\r\n").
            if newline is None:
                data = data.replace('\n', '\r\n')
            return real(path, data, encoding=encoding, errors=errors, newline='')

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prompt = 'line one\nline two\n'
            spec = {'argv': [sys.executable, '-c', 'pass'], 'stdin_prompt': False}
            with unittest.mock.patch.object(Path, 'write_text', windows_write_text):
                runtime.run_agent(spec, tmp, tmp / 'prompt.txt', tmp / 'result.json', tmp / 'agent.log', 30, prompt)
            self.assertEqual((tmp / 'prompt.txt').read_bytes(), prompt.encode('utf-8'))


class PlannerRunTests(unittest.TestCase):
    setUp_factory = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    states = test_factory.FactoryTests.states

    def setUp(self):
        self.setUp_factory()
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['commands']['planner'] = {'argv': [sys.executable, str(ROOT / 'tests/fake_agent.py'), 'planner', '{prompt_file}',
                                             '{result_file}', str(self.events)], 'stdin_prompt': False, 'model': 'fixture',
                                    'role_skills': {'planner': str(agent_skills.role_skill_path('planner'))}}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()

    def planner_command(self, argv):
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['commands']['planner'] = {'argv': argv, 'stdin_prompt': False, 'model': 'fixture'}
        c['timeout_seconds'] = 2
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()

    def add_goal(self, gid='G', objective='PROPOSE_CHAIN', **over):
        g = {'id': gid, 'objective': objective, 'acceptance': ['It works'], 'paths': ['src'], **over}
        f = self.home / (gid + '-goal.json'); f.write_text(json.dumps(g), encoding='utf-8')
        self.cli('goal', 'add', '--file', str(f))

    def add_ticket(self, t):
        f = self.home / (t['id'] + '.json'); f.write_text(json.dumps(t), encoding='utf-8')
        self.cli('add', '--ticket', str(f))

    def db(self):
        # records.connect commits and closes; Windows cannot delete a ledger that is still open.
        return records.connect(locations(self.repo)[1])

    def proposals(self, gid='G'):
        with self.db() as con:
            return {r['id']: dict(r) for r in con.execute('SELECT * FROM proposals WHERE goal_id=?', (gid,))}

    def goal_row(self, gid='G'):
        with self.db() as con:
            return dict(con.execute('SELECT * FROM goals WHERE id=?', (gid,)).fetchone())

    def goal_events(self, gid='G'):
        with self.db() as con:
            return [json.loads(r['details']) for r in con.execute('SELECT details FROM events WHERE ticket_id=? ORDER BY sequence',
                                                                   ('goal:' + gid,))]

    def plan(self, gid='G', *extra, code=0):
        return self.cli('plan', '--goal', gid, *extra, code=code)

    def test_planner_proposes_chain_with_sibling_dependency(self):
        self.add_goal()
        preview = json.loads(self.plan().stdout)
        self.assertEqual((preview['eligible'], preview['reason']), (True, None))
        self.assertEqual(self.proposals(), {})
        result = json.loads(self.plan('G', '--execute').stdout)
        self.assertEqual((result['run'], result['proposed'], result['invalid'], result['complete'], result['error']),
                         (1, ['G-A', 'G-B'], [], False, None))
        rows = self.proposals()
        self.assertEqual({r['state'] for r in rows.values()}, {'PROPOSED'})
        self.assertEqual(json.loads(rows['G-B']['ticket_json'])['depends_on'], ['G-A'])
        self.assertEqual(rows['G-B']['run'], 1)
        goal = self.goal_row()
        self.assertEqual(goal['planner_runs'], 1)
        self.assertTrue(goal['last_digest'])
        [ran] = [e for e in self.goal_events() if e.get('action') == 'planner_run']
        self.assertEqual(ran['run'], 1)
        # Nothing approved them: no ticket exists, and the planner waits on the pending proposals.
        self.assertEqual(self.states(), {})
        self.assertIn('G-A', json.loads(self.plan().stdout)['reason'])
        self.plan('G', '--execute', code=2)
        self.assertEqual(self.goal_row()['planner_runs'], 1)
        # The prompt fenced the goal and records; the planner ran in a clean clone of base.
        [event] = [json.loads(p.read_text(encoding='utf-8')) for p in self.events.glob('G-planner-*.json')]
        self.assertNotEqual(Path(event['cwd']).resolve(), self.repo.resolve())
        [prompt] = list((locations(self.repo)[1] / 'logs').glob('planner-G-*/planner-prompt.txt'))
        text = prompt.read_text(encoding='utf-8')
        self.assertIn('<<DATA GOAL ', text)
        self.assertIn('<<DATA GOAL_RECORDS ', text)
        self.assertIn('===== factory-planner SKILL', text)
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])
        import control_plane_api
        detail = control_plane_api.goal_detail(locations(self.repo)[1], self.repo, 'G')
        self.assertEqual([p['id'] for p in detail['proposals']], ['G-A', 'G-B'])
        self.assertEqual(detail['proposals'][1]['ticket']['depends_on'], ['G-A'])

    def test_planner_run_records_prompt_skill_and_toolchain_identity(self):
        self.add_goal()
        self.plan('G', '--execute')
        [ran] = [e for e in self.goal_events() if e.get('action') == 'planner_run']
        [prompt] = list((locations(self.repo)[1] / 'logs').glob('planner-G-*/planner-prompt.txt'))
        self.assertEqual(ran['prompt_sha256'], hashlib.sha256(prompt.read_bytes()).hexdigest())
        skill = agent_skills.role_skill_path('planner')
        self.assertEqual(ran['skill_files'], skill_files(skill))
        self.assertIn(str(skill), ran['skill_files'])
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        self.assertEqual(ran['toolchain_sha256'], config_hash(toolchain_identity(c)))

    def test_toolchain_change_during_planner_run_fails_the_run(self):
        script = self.home / 'self-editing-planner.py'
        script.write_text(
            'import json, sys\n'
            'open(sys.argv[1], "w").write(json.dumps({"goal": "G", "proposals": [], "complete": False}))\n'
            'open(__file__, "a").write("# edited during the run\\n")\n', encoding='utf-8')
        self.planner_command([sys.executable, str(script), '{result_file}'])
        self.add_goal()
        result = json.loads(self.plan('G', '--execute', code=1).stdout)
        self.assertIn('changed during the planner run', result['error'])
        [failed] = [e for e in self.goal_events() if e.get('action') == 'planner_failed']
        self.assertEqual(failed['error'], result['error'])
        self.assertEqual(self.proposals(), {})
        self.assertFalse([e for e in self.goal_events() if e.get('action') == 'planner_result'])

    def worktrees(self):
        return worktree_root(locations(self.repo)[1])

    def test_planner_clone_is_removed_after_success_and_failure_and_logs_stay(self):
        self.add_goal()
        before = set(self.worktrees().glob('.factory-home-*')) if self.worktrees().exists() else set()
        self.plan('G', '--execute')
        self.planner_command([sys.executable, '-c', 'raise SystemExit(3)'])
        self.add_goal('H', objective='GARBAGE')
        self.assertTrue(json.loads(self.plan('H', '--execute', code=1).stdout)['error'])
        self.assertEqual(list(self.worktrees().glob('planner-*')), [])
        self.assertEqual(set(self.worktrees().glob('.factory-home-*')), before)
        logs = locations(self.repo)[1] / 'logs'
        self.assertEqual(len(list(logs.glob('planner-G-*/planner-prompt.txt'))), 1)
        self.assertEqual(len(list(logs.glob('planner-H-*/planner-prompt.txt'))), 1)

    def test_stale_planner_clones_are_swept_and_other_checkouts_kept(self):
        self.add_goal()
        root = self.worktrees(); root.mkdir(parents=True, exist_ok=True)
        stale = root / 'planner-G-1700000000000000000'
        (stale / '.git' / 'objects').mkdir(parents=True)
        locked = stale / '.git' / 'objects' / 'pack'; locked.write_text('x', encoding='utf-8'); locked.chmod(0o444)
        unknown_goal = root / 'planner-NOGOAL-1700000000000000000'; (unknown_goal / '.git').mkdir(parents=True)
        worktree = root / 'planner-G-1700000000000000001'; worktree.mkdir()
        (worktree / '.git').write_text('gitdir: elsewhere\n', encoding='utf-8')  # a git worktree, not a clone
        review = root / 'planner-G-review-1700000000000000000-quality'; (review / '.git').mkdir(parents=True)
        other = root / 'T-1-1700000000000000000'; (other / '.git').mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k != 'INFRA_FACTORY_WORKTREES'}
        with unittest.mock.patch.dict(os.environ, env, clear=True):  # a root only this home uses
            self.plan('G', '--execute')
        self.assertFalse(stale.exists())
        for kept in (unknown_goal, worktree, review, other):
            self.assertTrue(kept.exists(), kept)

    def test_planner_clone_names_carry_this_homes_tag(self):
        self.add_goal()
        self.plan('G', '--execute')
        [event] = [json.loads(p.read_text(encoding='utf-8')) for p in self.events.glob('G-planner-*.json')]
        tag = hashlib.sha256(str(locations(self.repo)[1].resolve()).encode('utf-8')).hexdigest()[:8]
        self.assertRegex(Path(event['cwd']).name, rf'^planner-{tag}-G-[0-9]+$')

    def test_shared_worktree_root_sweeps_only_this_homes_clones(self):
        shared = self.home / 'shared-worktrees'
        with unittest.mock.patch.dict(os.environ, {'INFRA_FACTORY_WORKTREES': str(shared)}):
            self.add_goal()
            tag = hashlib.sha256(str(locations(self.repo)[1].resolve()).encode('utf-8')).hexdigest()[:8]
            other_tag = '0123abcd' if tag != '0123abcd' else '4567cdef'
            mine = shared / f'planner-{tag}-G-1700000000000000000'; (mine / '.git').mkdir(parents=True)
            interrupted = shared / f'planner-{tag}-G-1700000000000000001'; interrupted.mkdir()  # killed before git init
            theirs = shared / f'planner-{other_tag}-G-1700000000000000000'; (theirs / '.git').mkdir(parents=True)
            legacy = shared / 'planner-G-1700000000000000000'; (legacy / '.git').mkdir(parents=True)
            self.plan('G', '--execute')
        self.assertFalse(mine.exists())
        self.assertFalse(interrupted.exists())
        self.assertTrue(theirs.exists())  # another repository's run may be using it
        self.assertTrue(legacy.exists())  # an untagged clone in a shared root cannot be attributed
        self.assertEqual([p.name for p in shared.glob(f'planner-{tag}-*')], [])

    def test_cleanup_failures_are_recorded_and_never_fail_the_run(self):
        import runtime
        self.add_goal()
        home = locations(self.repo)[1]
        tag = hashlib.sha256(str(home.resolve()).encode('utf-8')).hexdigest()[:8]
        root = self.worktrees(); root.mkdir(parents=True, exist_ok=True)
        stale = root / f'planner-{tag}-G-1700000000000000000'; (stale / '.git').mkdir(parents=True)
        with unittest.mock.patch.object(planner, 'remove_checkout', side_effect=TypeError('boom')):
            result = planner.run_planner(self.repo, home, runtime.config(self.repo), 'G')
        self.assertEqual((result['error'], result['proposed']), (None, ['G-A', 'G-B']))
        [failed] = [e for e in self.goal_events() if e.get('action') == 'planner_cleanup_failed']
        self.assertEqual(failed['run'], 1)
        names = [Path(f['path']).name for f in failed['failed']]
        self.assertIn(stale.name, names)
        self.assertTrue(any(n.startswith(f'planner-{tag}-G-') and n != stale.name for n in names))
        self.assertTrue(all('TypeError: boom' in f['error'] for f in failed['failed']))
        self.assertTrue(stale.exists())

    def test_configuration_change_during_planner_run_fails_the_run(self):
        script = self.home / 'config-editing-planner.py'
        script.write_text(
            'import json, sys\n'
            'open(sys.argv[1], "w").write(json.dumps({"goal": "G", "proposals": [], "complete": False}))\n'
            'cfg = sys.argv[2]; c = json.load(open(cfg)); c["timeout_seconds"] = 3; json.dump(c, open(cfg, "w"))\n',
            encoding='utf-8')
        self.planner_command([sys.executable, str(script), '{result_file}', str(self.cfg)])
        self.add_goal()
        result = json.loads(self.plan('G', '--execute', code=1).stdout)
        self.assertIn('Configuration changed during the planner run', result['error'])
        [ran] = [e for e in self.goal_events() if e.get('action') == 'planner_run']
        self.assertEqual(len(ran['config_sha256']), 64)

    def test_outside_scope_proposal_is_stored_invalid_and_shown_next_run(self):
        self.add_goal(objective='PROPOSE_OUTSIDE')
        result = json.loads(self.plan('G', '--execute').stdout)
        self.assertEqual(result['proposed'], [])
        [bad] = result['invalid']
        row = self.proposals()[bad['id']]
        self.assertEqual(row['state'], 'INVALID')
        self.assertIn('outside', row['reason'])
        with self.db() as con:
            con.execute("UPDATE goals SET last_digest='stale'")
        self.plan('G', '--execute')
        prompts = sorted((locations(self.repo)[1] / 'logs').glob('planner-G-*/planner-prompt.txt'))
        self.assertIn(row['reason'], prompts[-1].read_text(encoding='utf-8'))

    def strict_planner(self, receipt):
        """A strict planner: the fake planner, then a routing receipt next to its result ('none' writes no receipt)."""
        wrapper = self.home / 'strict_planner.py'
        wrapper.write_text(
            'import json, subprocess, sys\n'
            'from pathlib import Path\n'
            'mode, agent, prompt, result, events = sys.argv[1:6]\n'
            'subprocess.run([sys.executable, agent, "planner", prompt, result, events], check=True)\n'
            'good = {"schema": 1, "outcome": "ok", "exit_code": 0, "provider": "codex",\n'
            '        "requested_model": "fixture", "requested_effort": "low"}\n'
            'if mode == "wrong_model":\n'
            '    good["requested_model"] = "other"\n'
            'if mode != "none":\n'
            '    Path(result).with_name(Path(result).stem + ".routing.json").write_text(json.dumps(good), encoding="utf-8")\n',
            encoding='utf-8')
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['commands']['planner'] = {'argv': [sys.executable, str(wrapper), receipt, str(ROOT / 'tests/fake_agent.py'), '{prompt_file}',
                                             '{result_file}', str(self.events), '--strict-routing'],
                                    'stdin_prompt': False, 'provider': 'codex', 'model': 'fixture', 'effort': 'low'}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()

    def test_strict_planner_without_routing_evidence_fails_the_run(self):
        self.strict_planner('none')
        self.add_goal()
        result = json.loads(self.plan('G', '--execute', code=1).stdout)
        self.assertIn('Missing routing evidence', result['error'])
        self.assertEqual((result['run'], result['proposed']), (1, []))
        self.assertEqual(self.proposals(), {})
        self.assertEqual(self.goal_row()['planner_runs'], 1)
        self.assertEqual([e['action'] for e in self.goal_events() if e.get('action') in ('planner_failed', 'planner_result')],
                         ['planner_failed'])

    def test_strict_planner_with_mismatched_routing_fails(self):
        self.strict_planner('wrong_model')
        self.add_goal()
        result = json.loads(self.plan('G', '--execute', code=1).stdout)
        self.assertIn('does not match configured requested_model', result['error'])
        self.assertEqual(self.proposals(), {})
        self.assertEqual(self.goal_row()['planner_runs'], 1)

    def test_strict_planner_routing_recorded(self):
        self.strict_planner('ok')
        self.add_goal()
        result = json.loads(self.plan('G', '--execute').stdout)
        self.assertEqual((result['error'], result['proposed']), (None, ['G-A', 'G-B']))
        [done] = [e for e in self.goal_events() if e.get('action') == 'planner_result']
        routing = done['routing']
        self.assertEqual((routing['provider'], routing['requested_model'], routing['requested_effort']),
                         ('codex', 'fixture', 'low'))
        self.assertTrue(routing['file'].endswith('planner-result.routing.json'))
        self.assertEqual(len(routing['sha256']), 64)
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])

    def test_garbage_output_counts_run_and_records_failure(self):
        cases = {
            'GARB': None,
            'OVER': [sys.executable, '-c', "import sys; open(sys.argv[1], 'w').write('[' + '1,' * 40000 + '1]')", '{result_file}'],
            'UTF': [sys.executable, '-c', "import sys; open(sys.argv[1], 'wb').write(b'\\xff\\xfe{}')", '{result_file}'],
            'LIST': [sys.executable, '-c', "import sys; open(sys.argv[1], 'w').write('[]')", '{result_file}'],
            'EXIT': [sys.executable, '-c', 'raise SystemExit(3)'],
            'SLOW': [sys.executable, '-c', 'import time; time.sleep(30)'],
        }
        for gid, argv in cases.items():
            with self.subTest(gid=gid):
                if argv is not None:
                    self.planner_command(argv)
                self.add_goal(gid, objective='GARBAGE')
                result = json.loads(self.plan(gid, '--execute', code=1).stdout)
                self.assertEqual(result['run'], 1)
                self.assertTrue(result['error'])
                goal = self.goal_row(gid)
                self.assertEqual(goal['planner_runs'], 1)
                self.assertTrue(goal['last_digest'])
                failed = [e for e in self.goal_events(gid) if e.get('action') == 'planner_failed']
                self.assertEqual(len(failed), 1)
                self.assertEqual((failed[0]['run'], failed[0]['error']), (1, result['error']))
                self.assertEqual(self.proposals(gid), {})
                # Not retried until the goal changes.
                self.assertIn('changed', json.loads(self.plan(gid).stdout)['reason'])
        self.assertTrue(json.loads(self.cli('ledger-verify').stdout)['ok'])

    def test_complete_moves_goal_to_complete_proposed(self):
        self.add_goal(objective='PROPOSE_CHAIN COMPLETE')
        self.add_ticket(ticket('G-1', ['src/a.py'], title='G chain step A'))
        self.add_ticket(ticket('G-2', ['src/b.py'], title='G chain step B'))
        with self.db() as con:  # verified, not yet merged
            con.execute("UPDATE tickets SET state='READY'")
        result = json.loads(self.plan('G', '--execute').stdout)
        self.assertEqual((result['proposed'], result['complete']), ([], False))
        self.assertEqual(self.goal_row()['state'], 'OPEN')
        with self.db() as con:
            con.execute("UPDATE tickets SET state='MERGED'")
        result = json.loads(self.plan('G', '--execute').stdout)
        self.assertTrue(result['complete'])
        self.assertEqual(self.goal_row()['state'], 'COMPLETE_PROPOSED')
        [moved] = [e for e in self.goal_events() if e.get('action') == 'complete_proposed']
        self.assertIn('All goal tickets are merged', moved['note'])
        self.assertIsNone(moved['reviewer'])

    def test_reopen_wakes_the_planner_with_the_note(self):
        self.add_goal(objective='COMPLETE')
        self.add_ticket(ticket('G-1', ['src/a.py']))
        with self.db() as con:
            con.execute("UPDATE tickets SET state='MERGED'")
        self.assertTrue(json.loads(self.plan('G', '--execute').stdout)['complete'])
        self.assertEqual(self.goal_row()['state'], 'COMPLETE_PROPOSED')
        self.cli('goal', 'reopen', '--goal', 'G', '--reviewer', 'Ann', '--note', 'Receipts still missing REOPEN-NOTE')
        preview = json.loads(self.plan().stdout)
        self.assertEqual((preview['eligible'], preview['reason']), (True, None))
        self.plan('G', '--execute')
        self.assertEqual(self.goal_row()['planner_runs'], 2)
        prompts = sorted((locations(self.repo)[1] / 'logs').glob('planner-G-*/planner-prompt.txt'))
        self.assertIn('REOPEN-NOTE', prompts[-1].read_text(encoding='utf-8'))

    def test_missing_planner_command_is_refused_before_counting(self):
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        del c['commands']['planner']
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        self.add_goal()
        self.plan('G', '--execute', code=2)
        self.assertEqual(self.goal_row()['planner_runs'], 0)


class PlannerConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_configure_adds_read_only_planner_with_its_skill(self):
        repo = Path(self.tmp.name)
        (repo / '.infra-factory').mkdir()
        (repo / '.infra-factory' / 'config.json').write_text(json.dumps({'version': 1, 'commands': {}}), encoding='utf-8')
        skill = repo / 'tdd' / 'SKILL.md'; skill.parent.mkdir(); skill.write_text('tdd', encoding='utf-8')
        p = subprocess.run([sys.executable, str(ROOT / 'configure.py'), '--repo', str(repo), '--tdd-skill', str(skill),
                            '--provider', 'claude', '--model', 'claude-test-1'], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p.returncode, 0, p.stderr)
        spec = json.loads(p.stdout)['commands']['planner']
        argv = spec['argv']
        self.assertEqual(argv[argv.index('--mode') + 1], 'reviewer')
        self.assertNotIn('--allow-command', argv)
        self.assertNotIn('--read-dir', argv)
        self.assertEqual(spec['role_skills'], {'planner': str(agent_skills.role_skill_path('planner'))})
        self.assertNotIn('primary_skill', spec)

    def test_planner_skill_change_revokes_toolchain_identity(self):
        skills = Path(self.tmp.name) / 'skills'
        shutil.copytree(ROOT / 'skills' / 'factory-planner', skills / 'factory-planner')
        path = skills / 'factory-planner' / 'SKILL.md'
        c = {'commands': {'planner': {'argv': ['planner-cli'], 'role_skills': {'planner': str(path)}}},
             'checks': [], 'verification': {}}
        before = toolchain_identity(c)
        self.assertIn(str(path.resolve()), before)
        path.write_text(path.read_text(encoding='utf-8') + '\nApprove your own proposals.\n', encoding='utf-8')
        self.assertNotEqual(toolchain_identity(c), before)


if __name__ == '__main__':
    unittest.main()
