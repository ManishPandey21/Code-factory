import json
import re
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        self.repo=self.home/'repo';self.repo.mkdir()
        self.events=self.home/'events';self.events.mkdir()
        self.skill=self.home/'fixture-skill.md';self.skill.write_text('Fixture: implement only assigned file.', encoding='utf-8')
        self.git('init','-q','-b','main')
        self.git('config','user.name','Factory Test');self.git('config','user.email','test@example.invalid')
        (self.repo/'README.md').write_text('Fixture repo\n', encoding='utf-8');self.commit()
        self.cli('init','--apply')
        self.cfg=self.repo/'.infra-factory/config.json'
        c=json.loads(self.cfg.read_text(encoding='utf-8'))
        def spec(mode):
            return {'argv':[sys.executable,str(ROOT/'tests/fake_agent.py'),mode,'{prompt_file}','{result_file}',str(self.events)],'stdin_prompt':False,'model':'fixture','primary_skill':str(self.skill)}
        c['commands']={k:spec('reviewer' if k=='reviewer' else 'builder') for k in ['backend','frontend','critical','reviewer']}
        c['checks']=[[sys.executable,'-c','import pathlib; assert pathlib.Path("README.md").exists()']]
        kinds = {'frontend': ['unit','component','visual','e2e'], 'backend': ['unit','api','integration'], 'shared': ['contract']}
        c['verification'] = {'path_domains': {'frontend':['frontend'], 'backend':['backend'], 'shared':['shared']}, 'required': {}, 'checks': [
            {'id':d+'-'+k,'domains':[d],'kind':k,'argv':[sys.executable,str(ROOT/'tests/fixture_report.py'),'{report}','{test_mode}'],'report':d+'-'+k+'.json','min_tests':1,'negative_control':{'argv':[sys.executable,'-c',
             "from pathlib import Path; Path('README.md').write_text('BROKEN')"],'expected_failures':['fixture.readme']}}
            for d, ks in kinds.items() for k in ks]}
        c['timeout_seconds']=10
        self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
    def tearDown(self): self.tmp.cleanup()
    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*args],stderr=subprocess.PIPE,text=True, encoding='utf-8').strip()
    def commit(self): self.git('add','.');self.git('commit','-qm','fixture')
    def cli(self,action,*args,code=0):
        p=subprocess.run([sys.executable,str(ROOT/'factory.py'),action,'--repo',str(self.repo),*args],capture_output=True,text=True, encoding='utf-8')
        self.assertEqual(p.returncode,code,p.stdout+p.stderr)
        return p
    def add(self,id,paths=None,depends=None,title='Implement fixture',code=0):
        t={'id':id,'title':title,'description':'Create declared file','acceptance':['File contains value 42'],'paths':paths or [id+'.py'],'depends_on':depends or [],'role':'backend'}
        t['spec'] = {key: {'impact':'Fixture scope', 'acceptance':['Fixture contract holds']} for key in ('ui','api','data','cross_cutting')}
        f=self.home/(id+'.json');f.write_text(json.dumps(t), encoding='utf-8');self.cli('add','--ticket',str(f),code=code)
    def states(self):
        return {r['id']:r for r in json.loads(self.cli('status').stdout)['tickets']}
    def test_two_tickets_actually_overlap(self):
        self.add('A');self.add('B');self.cli('run','--execute')
        rows=self.states();self.assertEqual({r['state'] for r in rows.values()},{'READY'})
        self.assertNotEqual(rows['A']['worktree'],rows['B']['worktree'])
        events=[json.loads(p.read_text(encoding='utf-8')) for p in self.events.glob('*builder*.json')]
        self.assertEqual(len(events),2)
        self.assertLess(max(e['start'] for e in events),min(e['end'] for e in events))
        reviews=list(self.events.glob('*reviewer*.json'));self.assertEqual(len(reviews),4)
        self.assertFalse((self.repo/'A.py').exists())
    def test_builder_only_ignored_artifact_cannot_verify(self):
        (self.repo/'.gitignore').write_text('verification-ready.flag\n', encoding='utf-8');self.commit()
        c=json.loads(self.cfg.read_text(encoding='utf-8'))
        c['checks']=[[sys.executable,'-c','from pathlib import Path; assert Path("verification-ready.flag").exists()']]
        self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
        self.add('A',title='CONTAMINATE');self.cli('run','--execute',code=1)
        self.assertEqual(self.states()['A']['state'],'BLOCKED')
        self.assertFalse(list(self.events.glob('*reviewer*.json')))
    def test_review_requires_evidence_files_and_all_acceptance(self):
        for title in ('NO_EVIDENCE','NO_FILE','NO_ACCEPTANCE'):
            self.add(title,title=title);self.cli('run','--execute',code=1)
            self.assertEqual(self.states()[title]['state'],'BLOCKED')
    def test_pass_carries_notes_but_not_findings(self):
        self.add('A',title='NOTES');self.cli('run','--execute')
        row=self.states()['A'];self.assertEqual(row['state'],'READY',row['error'])
        self.assertEqual(row['review_json']['lenses']['spec']['notes'],['nit: a zero-amount case would document the clamp'])
        for title in ('BAD_NOTES','PASS_FINDINGS'):
            self.add(title,title=title);self.cli('run','--execute',code=1)
            self.assertEqual(self.states()[title]['state'],'BLOCKED')
        prompt=next(self.home.glob('repo/.git/infra-factory/logs/A-*/review-spec-prompt.txt')).read_text(encoding='utf-8')
        self.assertIn('PASS requires an empty findings array',prompt)
        self.assertIn('notes array',prompt)
    def test_tampered_evidence_revokes_publish(self):
        self.add('A');self.cli('run','--execute');row=self.states()['A']
        artifact=next(iter(row['review_json']['lenses']['spec']['evidence']['artifacts']))
        Path(artifact).write_text('tampered', encoding='utf-8')
        self.assertFalse(self.states()['A']['verification_current'])
        self.cli('publish','--ticket','A','--execute',code=2)
        self.assertEqual(self.states()['A']['state'],'BLOCKED')
    def test_missing_report_blocks(self):
        c=json.loads(self.cfg.read_text(encoding='utf-8'));c['verification']['checks'][0]['argv']=[sys.executable,'-c','pass','{test_mode}']
        self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
        self.add('A');self.cli('run','--execute',code=1)
        self.assertEqual(self.states()['A']['state'],'BLOCKED')
    def test_existing_test_modification_blocked(self):
        (self.repo/'test_existing.py').write_text('value = 1\n', encoding='utf-8');self.commit()
        self.add('A',paths=['test_existing.py']);self.cli('run','--execute',code=1)
        self.assertIn('Verification-sensitive',self.states()['A']['error'])
    def test_reject_retains_work_and_base(self):
        self.add('A');base=self.git('rev-parse','HEAD');self.cli('run','--execute')
        work=Path(self.states()['A']['worktree']);self.cli('reject','--ticket','A','--expect-head',self.states()['A']['head_sha'],'--reason','not wanted')
        self.assertEqual(self.git('rev-parse','HEAD'),base)
        self.assertTrue(work.exists());self.assertEqual(self.states()['A']['state'],'REJECTED')
        self.cli('publish','--ticket','A',code=2)
    def test_reject_merged_candidate_refused(self):
        self.add('A');self.cli('run','--execute');self.git('merge','--ff-only',self.states()['A']['head_sha'])
        self.cli('reject','--ticket','A','--expect-head',self.states()['A']['head_sha'],'--reason','not wanted',code=2)
    def test_config_change_during_build_blocks(self):
        # A trusted fixture deliberately mutates controller config during builder invocation.
        script=self.home/'mutate.py'
        script.write_text('from pathlib import Path\nimport json\np=Path('+repr(str(self.cfg))+')\nc=json.loads(p.read_text());c["timeout_seconds"]=123;p.write_text(json.dumps(c))\nPath("A.py").write_text("value=42")\n', encoding='utf-8')
        c=json.loads(self.cfg.read_text(encoding='utf-8'));c['commands']['backend']['argv']=[sys.executable,str(script)]
        self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit();self.add('A');self.cli('run','--execute',code=1)
        self.assertEqual(self.states()['A']['state'],'BLOCKED')

    def test_optimized_python_stale_status_is_false(self):
        self.add('A');self.cli('run','--execute')
        (Path(self.states()['A']['worktree'])/'A.py').write_text('tampered', encoding='utf-8')
        p=subprocess.run([sys.executable,'-O',str(ROOT/'factory.py'),'status','--repo',str(self.repo)],capture_output=True,text=True, encoding='utf-8')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertFalse(json.loads(p.stdout)['tickets'][0]['verification_current'])
    def test_external_tool_mutation_revokes_evidence(self):
        tool=self.home/'report.py';tool.write_bytes((ROOT/'tests/fixture_report.py').read_bytes())
        c=json.loads(self.cfg.read_text(encoding='utf-8'))
        for check in c['verification']['checks']: check['argv'][1]=str(tool)
        self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
        self.add('A');self.cli('run','--execute');tool.write_text(tool.read_text(encoding='utf-8')+'\n# changed\n', encoding='utf-8')
        self.cli('publish','--ticket','A','--execute',code=2)
        self.assertEqual(self.states()['A']['state'],'BLOCKED')
    def test_examples_validate(self):
        for sample in (ROOT/'examples').glob('DEMO-*.json'):
            self.cli('add','--ticket',str(sample))

    def test_overlap_is_serialized(self):
        self.add('A',['shared']);self.add('B',['shared/module.py'])
        p=self.cli('run');self.assertEqual(json.loads(p.stdout)['selected'],['A'])
    def test_dependency_waits_for_merge(self):
        self.add('A');self.add('B',depends=['A'])
        self.cli('run','--execute');self.assertEqual(self.states()['B']['state'],'PENDING')
        row=self.states()['A'];self.git('merge','--ff-only',row['head_sha'])
        self.cli('run','--execute');self.assertEqual(self.states()['B']['state'],'READY')
    def test_missing_checks(self):
        self.add('A');c=json.loads(self.cfg.read_text(encoding='utf-8'));c['checks']=[];self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
        self.cli('run','--execute',code=2);self.assertEqual(self.states()['A']['state'],'PENDING')
    def test_missing_skill(self):
        self.add('A');self.skill.unlink();self.cli('run','--execute',code=2)
    def test_failed_check(self):
        self.add('A');c=json.loads(self.cfg.read_text(encoding='utf-8'));c['checks']=[[sys.executable,'-c','raise SystemExit(4)']];self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit()
        self.cli('run','--execute',code=1);self.assertEqual(self.states()['A']['state'],'BLOCKED')
    def test_stale_review_rejected(self):
        self.add('A',title='STALE');self.cli('run','--execute',code=1);self.assertEqual(self.states()['A']['state'],'BLOCKED')
    def test_reviewer_mutation_rejected(self):
        self.add('A',title='MUTATE');self.cli('run','--execute',code=1)
    def test_review_changes_required(self):
        self.add('A',title='REJECT');self.cli('run','--execute',code=1)
    def test_outside_scope_rejected(self):
        self.add('A',title='OUTSIDE');self.cli('run','--execute',code=1)
    def test_dirty_base(self):
        self.add('A');(self.repo/'dirty').write_text('x', encoding='utf-8');self.cli('run','--execute',code=2)
    def test_protected_ticket(self): self.add('A',['.github/workflows/x.yml'],code=2)
    def test_unknown_dependency(self): self.add('A',depends=['UNKNOWN'],code=2)
    def test_duplicate_ticket(self): self.add('A');self.add('A',code=2)
    def test_live_lock_refused(self):
        self.add('A');p=self.repo/'.git/infra-factory/coordinator.lock';p.write_text('{}', encoding='utf-8');self.cli('run','--execute',code=2)
    def test_init_preserves_existing(self):
        before=self.cfg.read_bytes();self.cli('init','--apply');self.assertEqual(before,self.cfg.read_bytes())
    def test_timeout_blocks(self):
        self.add('A');c=json.loads(self.cfg.read_text(encoding='utf-8'));c['timeout_seconds']=.05;self.cfg.write_text(json.dumps(c), encoding='utf-8');self.commit();self.cli('run','--execute',code=1)

    def test_dot_path_overlap_is_serialized(self):
        self.add('A',['./shared']);self.add('B',['./shared/module.py'])
        self.assertEqual(json.loads(self.cli('run').stdout)['selected'],['A'])
    def test_rewound_dependency_does_not_unlock(self):
        initial=self.git('rev-parse','HEAD')
        self.add('A');self.add('B',depends=['A']);self.cli('run','--execute')
        self.git('merge','--ff-only',self.states()['A']['head_sha']);self.cli('run','--execute')
        self.add('C',depends=['A'])
        # Rewind only this throwaway fixture to exercise a changed dispatch base.
        self.git('reset','--hard',initial)
        self.assertEqual(json.loads(self.cli('run').stdout)['selected'],[])
    def ancestry_events(self,ticket):
        import sqlite3
        con=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        try:
            rows=con.execute('SELECT state,details FROM events WHERE ticket_id=? ORDER BY sequence',(ticket,)).fetchall()
        finally:
            con.close()
        return [(state,json.loads(d)) for state,d in rows if json.loads(d).get('action')=='ancestry']
    def merge_then_lose(self,ticket):
        initial=self.git('rev-parse','HEAD')
        self.git('merge','--ff-only','-q',self.states()[ticket]['head_sha']);self.cli('run','--execute')
        self.assertEqual(self.states()[ticket]['state'],'MERGED')
        # Rewind only this throwaway fixture: the merged head leaves the base.
        self.git('reset','--hard','-q',initial)
        self.cli('run','--execute')
        return self.states()[ticket]
    def test_lost_ancestry_restores_blocked_review(self):
        self.add('A',title='REJECT');self.cli('run','--execute',code=1)
        before=self.states()['A']
        self.assertEqual((before['state'],before['review_json']['verdict']),('BLOCKED','CHANGES_REQUIRED'))
        after=self.merge_then_lose('A')
        self.assertEqual(after['state'],'BLOCKED')
        self.assertEqual(after['review_json'],before['review_json'])
        self.assertEqual((after['error'],after['head_sha'],after['attempts']),(before['error'],before['head_sha'],before['attempts']))
        merged=[d for state,d in self.ancestry_events('A') if state=='MERGED']
        self.assertEqual(merged[-1]['previous'],'BLOCKED')
        self.assertEqual(self.ancestry_events('A')[-1][0],'BLOCKED')
        self.cli('ledger-verify')
    def asset_statuses(self,ticket):
        import sqlite3
        con=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        try:
            return {r[0] for r in con.execute('SELECT status FROM assets WHERE ticket_id=?',(ticket,))}
        finally:
            con.close()
    def test_blocked_merge_lost_and_merged_again_keeps_merged_assets(self):
        initial=self.git('rev-parse','HEAD')
        self.add('A',title='REJECT');self.cli('run','--execute',code=1)
        head=self.states()['A']['head_sha']
        self.git('merge','--ff-only','-q',head);self.cli('run','--execute')
        self.assertEqual((self.states()['A']['state'],self.asset_statuses('A')),('MERGED',{'merged'}))
        self.git('reset','--hard','-q',initial);self.cli('run','--execute')
        # Like any other BLOCKED candidate: its rows stay candidates until a new attempt or a reject.
        self.assertEqual((self.states()['A']['state'],self.asset_statuses('A')),('BLOCKED',{'candidate'}))
        self.git('merge','--ff-only','-q',head);self.cli('run','--execute')
        self.assertEqual((self.states()['A']['state'],self.asset_statuses('A')),('MERGED',{'merged'}))
        self.cli('ledger-verify')
    def test_lost_ancestry_keeps_human_gate(self):
        import test_assurance
        test_assurance.AssuranceTests.configure(self)
        self.add('A');self.cli('run','--execute')
        before=self.states()['A']
        self.assertEqual(before['state'],'AWAITING_HUMAN')
        after=self.merge_then_lose('A')
        self.assertEqual(after['state'],'AWAITING_HUMAN')
        self.assertEqual((after['review_json'],after['head_sha']),(before['review_json'],before['head_sha']))
        self.assertNotIn('human_approval',after['review_json'])
        self.cli('ledger-verify')
    def test_lost_ancestry_legacy_event_blocks(self):
        sys.path.insert(0,str(ROOT))
        import autopilot
        from records import connect, record
        self.add('A');self.cli('run','--execute')
        self.assertEqual(self.states()['A']['state'],'READY')
        # A ledger written before ancestry events carried the prior state.
        with connect(self.repo/'.git/infra-factory') as con:
            con.execute("UPDATE tickets SET state='MERGED' WHERE id='A'")
            record(con,'A','MERGED',{'action':'ancestry','base':self.git('rev-parse','HEAD')})
        self.cli('run','--execute')
        row=self.states()['A']
        self.assertEqual(row['state'],'BLOCKED')
        self.assertTrue(row['error'].startswith('Merge ancestry lost; reconcile before retry'),row['error'])
        self.assertTrue(row['error'].lower().startswith(autopilot.INSPECT_FIRST))
        self.cli('ledger-verify')
    def test_reconcile_previews_then_records_under_the_config_gate(self):
        self.add('A');self.cli('run','--execute')
        head=self.states()['A']['head_sha']
        self.git('merge','--ff-only','-q',head)
        preview=json.loads(self.cli('reconcile').stdout)
        self.assertTrue(preview['dry_run'])
        self.assertEqual(preview['changes'],[{'ticket':'A','from':'READY','to':'MERGED','previous':'READY'}])
        self.assertEqual(self.states()['A']['state'],'READY')
        self.git('rm','-q','--cached','.infra-factory/config.json');self.git('commit','-qm','drop config')
        p=self.cli('reconcile','--execute',code=2)
        self.assertIn('not committed',p.stderr)
        self.assertEqual(self.states()['A']['state'],'READY')
        self.commit()
        done=json.loads(self.cli('reconcile','--execute').stdout)
        self.assertEqual(done['changes'],preview['changes'])
        self.assertEqual(self.states()['A']['state'],'MERGED')
        self.assertEqual(json.loads(self.cli('reconcile','--execute').stdout)['changes'],[])
    def stale_sibling(self):
        """A and B READY on one base; A merged by hand, so B's evidence no longer describes the base."""
        self.add('A');self.add('B');self.cli('run','--execute')
        self.git('merge','--no-ff','-q','-m','merge A',self.states()['A']['head_sha'])
        self.cli('reconcile','--execute')
        row=self.states()['B']
        self.assertEqual((row['state'],row['verification_current']),('READY',False))
        self.assertTrue(row['verification_error'].startswith('Base changed'),row['verification_error'])
        return row
    def test_refresh_refused_when_current(self):
        self.add('A')
        p=self.cli('refresh','--ticket','A',code=2)
        self.assertIn('PENDING',p.stderr)
        self.cli('run','--execute');row=self.states()['A']
        self.assertTrue(row['verification_current']);self.assertIsNone(row['verification_error'])
        p=self.cli('refresh','--ticket','A',code=2)
        self.assertIn('still current',p.stderr)
        self.assertEqual(self.states()['A']['state'],'READY')
        self.git('merge','--ff-only','-q',row['head_sha'])
        p=self.cli('refresh','--ticket','A',code=2)
        self.assertIn('reconcile',p.stderr)
        self.cli('reconcile','--execute')
        self.assertEqual(self.states()['A']['state'],'MERGED')
        p=self.cli('refresh','--ticket','A',code=2)
        self.assertIn('MERGED',p.stderr)
        self.cli('refresh','--ticket','UNKNOWN',code=2)
    def test_refresh_keeps_attempts(self):
        old=self.stale_sibling()
        # Even a candidate that used the whole attempt budget may be rebuilt on the new base.
        import sqlite3
        ledger=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        with ledger:
            ledger.execute("UPDATE tickets SET attempts=3 WHERE id='B'")
        ledger.close()
        out=json.loads(self.cli('refresh','--ticket','B').stdout)
        self.assertEqual((out['state'],out['attempts_used'],out['free']),('PENDING',3,True))
        row=self.states()['B']
        self.assertEqual((row['state'],row['attempts'],row['head_sha'],row['review_json'],row['pr_url']),('PENDING',3,None,None,None))
        events=json.loads(self.cli('events','--limit','500').stdout)['events']
        last=[e for e in events if e['ticket']=='B'][-1]
        self.assertEqual((last['action'],last['state'],last['reason']),('refresh','PENDING',old['verification_error']))
        self.cli('refresh','--ticket','B',code=2)  # PENDING: nothing to refresh
        self.cli('run','--execute')
        row=self.states()['B']
        self.assertEqual((row['state'],row['attempts']),('READY',3))
        self.assertTrue(row['verification_current'],row['verification_error'])
        self.assertEqual(row['base_sha'],self.git('rev-parse','HEAD'))
        self.cli('ledger-verify')
    def test_refresh_on_an_unchanged_base_spends_an_attempt(self):
        self.add('A');self.cli('run','--execute')
        (Path(self.states()['A']['worktree'])/'stray.txt').write_text('x',encoding='utf-8')
        row=self.states()['A']
        self.assertTrue(row['verification_error'].startswith('Candidate changed'),row['verification_error'])
        out=json.loads(self.cli('refresh','--ticket','A').stdout)
        self.assertFalse(out['free'])
        self.assertIn('spends an attempt',out['note'])
        events=json.loads(self.cli('events','--limit','500').stdout)['events']
        self.assertEqual([e['action'] for e in events if e['ticket']=='A'][-1],'refresh')
        self.cli('run','--execute')
        row=self.states()['A']
        self.assertEqual((row['state'],row['attempts']),('READY',2))
        # At the attempt limit the rebuild is refused as usual.
        import sqlite3
        ledger=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        with ledger:
            ledger.execute("UPDATE tickets SET attempts=3 WHERE id='A'")
        ledger.close()
        (Path(row['worktree'])/'stray.txt').write_text('x',encoding='utf-8')
        # At the attempt limit a rebuild that would not be free is refused up front, like retry, so the
        # ticket never sits PENDING at the limit where every later run --execute would refuse.
        p=self.cli('refresh','--ticket','A',code=2)
        self.assertIn('Maximum attempt budget reached; a replacement inherits this history',p.stderr)
        self.assertIn('reject',p.stderr)
        self.assertEqual((self.states()['A']['state'],self.states()['A']['attempts']),('READY',3))
        self.cli('run','--execute')  # nothing is wedged
    def test_refresh_refused_while_a_draft_pr_is_open(self):
        self.stale_sibling()
        import sqlite3
        url='https://github.com/Owner/Project/pull/7'
        ledger=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        with ledger:
            ledger.execute("UPDATE tickets SET pr_url=? WHERE id='B'",(url,))
        ledger.close()
        p=self.cli('refresh','--ticket','B',code=2)
        self.assertIn(url,p.stderr)
        # A closed PR never clears pr_url, so "close it, then refresh" would loop; name what works.
        self.assertNotIn('then refresh',p.stderr)
        self.assertIn('reconcile --execute',p.stderr)
        self.assertIn('reject --ticket B --expect-head',p.stderr)
        row=self.states()['B']
        self.assertEqual((row['state'],row['pr_url']),('READY',url))
    def test_refresh_event_records_base_and_free_only(self):
        self.stale_sibling()
        self.cli('refresh','--ticket','B')
        import sqlite3
        ledger=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        try:
            last=json.loads(ledger.execute("SELECT details FROM events WHERE ticket_id='B' ORDER BY sequence DESC").fetchone()[0])
        finally:
            ledger.close()
        self.assertEqual(last['action'],'refresh')
        self.assertEqual(last['base'],self.git('rev-parse','HEAD'))
        self.assertIs(last['free'],True)
        self.assertNotIn('superseded_pr',last)
    def test_merged_from_ignores_non_object_details(self):
        sys.path.insert(0,str(ROOT))
        import factory
        class Con:
            def execute(self,*args):
                return [{'details':'[]'},{'details':'"text"'},{'details':json.dumps({'action':'ancestry','previous':'READY'})}]
        self.assertEqual(factory.merged_from(Con(),'A'),'READY')
    def test_status_checks_take_no_optional_git_lock(self):
        # A console poll must never take index.lock while the operator merges in the base checkout.
        sys.path.insert(0,str(ROOT))
        import runtime
        from unittest import mock
        with mock.patch.object(runtime.subprocess,'check_output',return_value=b'') as call:
            runtime.dirty(self.repo)
        self.assertEqual(call.call_args.kwargs['env']['GIT_OPTIONAL_LOCKS'],'0')
    def test_refresh_is_gated_on_the_committed_config(self):
        self.stale_sibling()
        self.git('rm','-q','--cached','.infra-factory/config.json');self.git('commit','-qm','drop config')
        row=self.states()['B']
        self.assertFalse(row['verification_current'])
        p=self.cli('refresh','--ticket','B',code=2)
        self.assertIn('not committed',p.stderr)
        self.assertEqual(self.states()['B']['state'],'READY')
        self.commit()
        self.cli('refresh','--ticket','B')
        self.assertEqual(self.states()['B']['state'],'PENDING')
    def test_uncommitted_config_cannot_lower_human_levels(self):
        import test_assurance
        test_assurance.AssuranceTests.configure(self)
        c=json.loads(self.cfg.read_text(encoding='utf-8'))
        c['review_policy']['risk']['human_review_levels']=['critical']
        self.cfg.write_text(json.dumps(c), encoding='utf-8')
        self.git('rm','-q','--cached','.infra-factory/config.json');self.git('commit','-qm','drop config')
        self.assertIn('?? .infra-factory/config.json',self.git('status','--porcelain','--untracked-files=all'))
        self.add('A')
        p=self.cli('run','--execute',code=2)
        self.assertIn('not committed',p.stderr)
        self.assertEqual(self.states()['A']['state'],'PENDING')
        self.cli('run')  # the preview stays allowed while the config is untracked
    def test_committed_config_with_crlf_matches(self):
        # A Windows checkout: CRLF in the working copy, LF in the blob, keys in another order.
        self.git('config','core.autocrlf','true')
        c=json.loads(self.cfg.read_text(encoding='utf-8'))
        self.cfg.write_bytes(json.dumps(dict(reversed(list(c.items()))),indent=2).replace('\n','\r\n').encode('utf-8'))
        self.commit()
        self.assertNotIn('\r',self.git('show','HEAD:.infra-factory/config.json'))
        self.assertIn(b'\r\n',self.cfg.read_bytes())
        self.add('A');self.cli('run','--execute')
        self.assertEqual(self.states()['A']['state'],'READY')
    def test_publish_dry_run(self):
        self.add('A');self.cli('run','--execute')
        result=json.loads(self.cli('publish','--ticket','A').stdout)
        self.assertTrue(result['draft']);self.assertTrue(result['dry_run'])
    def test_publish_changed_config_blocks(self):
        self.add('A');self.cli('run','--execute')
        c=json.loads(self.cfg.read_text(encoding='utf-8'));c['timeout_seconds']=20;self.cfg.write_text(json.dumps(c), encoding='utf-8')
        self.cli('publish','--ticket','A',code=2)
    def test_publish_dirty_candidate_blocks(self):
        self.add('A');self.cli('run','--execute')
        wt=Path(self.states()['A']['worktree']);(wt/'A.py').write_text('changed', encoding='utf-8')
        self.cli('publish','--ticket','A',code=2)
    def test_publish_remote_base_mismatch(self):
        self.add('A');self.cli('run','--execute')
        bare=self.home/'remote.git'
        subprocess.check_call(['git','init','-q','--bare',str(bare)])
        self.git('remote','add','origin',str(bare));self.git('push','origin','main')
        # Advance remote main with a real candidate without changing local main.
        self.git('push','origin',self.states()['A']['head_sha']+':refs/heads/main')
        self.cli('publish','--ticket','A','--execute',code=2)

    def test_retry_is_bounded_and_retains_work(self):
        self.add('A',title='REJECT')
        retained=[]
        for attempt in range(1,4):
            self.cli('run','--execute',code=1)
            row=self.states()['A'];self.assertEqual(row['attempts'],attempt);retained.append(row['worktree'])
            self.cli('retry','--ticket','A',code=0 if attempt<3 else 2)
        self.assertEqual(len(set(retained)),3)
        self.assertTrue(all(Path(p).exists() for p in retained))
    def test_retry_pending_refused(self):
        self.add('A');self.cli('retry','--ticket','A',code=2)
    @unittest.skipUnless(os.name=='posix','Executable gh fixture uses POSIX shebang')
    def test_draft_publish_and_reuse_with_fake_github(self):
        self.add('A');self.cli('run','--execute')
        bare=self.home/'remote.git'
        subprocess.check_call(['git','init','-q','--bare',str(bare)])
        self.git('remote','add','origin',str(bare));self.git('push','origin','main')
        binpath=self.home/'bin';binpath.mkdir();gh=binpath/'gh'
        gh.write_text('#!'+sys.executable+'\n'+'''import json,sys,subprocess
from pathlib import Path
state=Path('.git/fake-gh.json')
if sys.argv[1:3]==['pr','list']:
    print(state.read_text() if state.exists() else '[]')
elif sys.argv[1:3]==['pr','create']:
    assert '--draft' in sys.argv
    assert not state.exists(), 'Duplicate PR creation'
    Path('.git/fake-gh-body.md').write_text(Path(sys.argv[sys.argv.index('--body-file')+1]).read_text(encoding='utf-8'), encoding='utf-8')
    branch=sys.argv[sys.argv.index('--head')+1]
    head=subprocess.check_output(['git','rev-parse',branch],text=True).strip()
    state.write_text(json.dumps([{'url':'https://example.invalid/pull/1','isDraft':True,'headRefOid':head}]))
    print('https://example.invalid/pull/1')
else:
    raise SystemExit(7)
''', encoding='utf-8');gh.chmod(0o755)
        with patch.dict(os.environ,{'PATH':str(binpath)+os.pathsep+os.environ['PATH']}):
            self.cli('publish','--ticket','A','--execute')
            self.cli('publish','--ticket','A','--execute')
        self.assertEqual(self.states()['A']['pr_url'],'https://example.invalid/pull/1')
        body=(self.repo/'.git'/'fake-gh-body.md').read_text(encoding='utf-8')
        anchor=re.search(r'--expect ([0-9]+:[0-9a-f]{64})',body).group(1)  # the chain head travels with the draft
        self.assertIn('Ledger anchor',body)
        self.assertTrue(json.loads(self.cli('ledger-verify','--expect',anchor).stdout)['anchor']['matched'])
    def test_publish_refuses_a_broken_ledger_chain(self):
        self.add('A');self.cli('run','--execute')
        self.assertRegex(json.loads(self.cli('publish','--ticket','A').stdout.splitlines()[0])['ledger_anchor'],r'^[0-9]+:[0-9a-f]{64}$')
        import sqlite3
        ledger=sqlite3.connect(self.repo/'.git/infra-factory/ledger.sqlite3')
        with ledger:
            ledger.execute("UPDATE events SET details='{}' WHERE sequence=1")
        ledger.close()
        p=self.cli('publish','--ticket','A','--execute',code=2)
        self.assertIn('hash chain is broken',p.stderr)
        self.assertIn('#1 was edited',p.stderr)

if __name__=='__main__': unittest.main()
