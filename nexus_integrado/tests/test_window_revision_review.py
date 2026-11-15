"""Offline fake-cursor revision tests; not PostgreSQL migration acceptance."""
from datetime import timedelta
import ast
from pathlib import Path
import unittest
from nexus_adaptacao import family_pilot_window as window

class RevisionCursor:
    def __init__(self,now):
        self.now=now;self.row=(now-timedelta(minutes=10),now-timedelta(minutes=5),300,None,now-timedelta(hours=1))
        self.history={};self.result=None;self.rowcount=0;self.queries=[];self.clock_count=0;self.delay_at=None
    def execute(self,sql,params=None):
        self.queries.append(sql)
        if sql=='SELECT CLOCK_TIMESTAMP()':
            self.clock_count+=1
            if self.clock_count==self.delay_at:self.now+=timedelta(hours=1)
            self.result=(self.now,)
        elif sql.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id,created_at'):
            self.result=self.row
        elif sql.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id'):
            self.result=self.row[:4]
        elif sql.startswith('SELECT opens_at,closes_at,duration_seconds FROM'):
            self.result=self.history.get(params[1])
        elif sql.startswith('INSERT INTO nexus_family_pilot_window_history'):
            key=params[0]
            if key in self.history:raise ValueError('duplicate run ID')
            self.history[key]=(params[2],params[3],params[4])
        elif sql.startswith('UPDATE nexus_family_pilot_window'):
            self.row=(params[0],params[1],params[2],params[3],self.row[4]);self.rowcount=1
        else:raise AssertionError(sql)
    def fetchone(self):return self.result

class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.now=window.parse_local_start('2026-10-31','18:00');self.cur=RevisionCursor(self.now)
        self.old=self.cur.row
        self.args=dict(run_id='review-run-000001', expected_opens_at=self.old[0],
            expected_closes_at=self.old[1],expected_run_id=None,
            starts_at=self.now+timedelta(minutes=5),actor_id='authorized-owner-fixture',
            approval_id='approval-fixture',reason='new explicitly approved round',
            approval_expires_at=self.now+timedelta(minutes=10))
    def replace(self,**kwargs):return window.replace_closed_window(self.cur,'clinic-fixture',**(self.args|kwargs))
    def test_archives_old_unchanged_and_distinct_two_hour_run(self):
        result=self.replace()
        self.assertEqual(self.old[:3],self.cur.history[result['previous_run_id']])
        self.assertEqual(2,len(self.cur.history));self.assertEqual(timedelta(hours=2),self.cur.row[1]-self.cur.row[0])
        self.assertEqual(self.old[4],self.cur.row[4])
        self.assertFalse(any('DELETE' in q for q in self.cur.queries))
    def test_current_read_is_locked_with_fresh_clock(self):
        self.replace();row=window.locked_current_window(self.cur,'clinic-fixture')
        self.assertEqual(self.args['run_id'],row['run_id']);self.assertEqual(self.now,row['database_now'])
        self.assertTrue(any(q.endswith('FOR SHARE') for q in self.cur.queries))
    def test_short_profile_preserves_duration_and_run_in_projection_and_history(self):
        result=self.replace(duration_seconds=300)
        self.assertEqual(300,self.cur.row[2])
        self.assertEqual(self.args['run_id'],self.cur.row[3])
        self.assertEqual(timedelta(seconds=300),self.cur.row[1]-self.cur.row[0])
        row=window.locked_current_window(self.cur,'clinic-fixture')
        self.assertEqual(result['run_id'],row['run_id'])
        self.assertEqual(300,row['duration_seconds'])
        self.assertEqual(self.cur.row[:3],self.cur.history[result['run_id']])
    def test_cas_rejects_stale_revision_before_writes(self):
        with self.assertRaises(PermissionError):self.replace(expected_closes_at=self.old[1]+timedelta(seconds=1))
        self.assertEqual({},self.cur.history);self.assertEqual(self.old,self.cur.row)
    def test_active_or_future_prior_window_cannot_be_replaced(self):
        self.cur.now=self.old[0]
        with self.assertRaises(PermissionError):self.replace()
        self.assertEqual({},self.cur.history)
    def test_past_start_or_expired_approval_rejected(self):
        for changes in ({'starts_at':self.now},{'approval_expires_at':self.now}):
            with self.subTest(changes=changes),self.assertRaises(PermissionError):self.replace(**changes)
        self.assertEqual({},self.cur.history)
    def test_repeat_cannot_reopen_same_window(self):
        self.replace();old=self.cur.row
        with self.assertRaises(PermissionError):self.replace()
        self.assertEqual(old,self.cur.row);self.assertEqual(2,len(self.cur.history))
    def test_delay_after_history_insert_does_not_update_projection(self):
        self.cur.delay_at=2
        with self.assertRaises(PermissionError):self.replace()
        self.assertEqual(self.old,self.cur.row) # caller MUST rollback history writes too
    def test_immutable_evidence_checked_for_later_round(self):
        self.replace();old=self.cur.row;self.cur.now=old[1]+timedelta(minutes=1)
        self.cur.history[self.args['run_id']]=(old[0],old[1]+timedelta(seconds=1),7200)
        with self.assertRaises(PermissionError):self.replace(run_id='review-run-000002',expected_opens_at=old[0],expected_closes_at=old[1],expected_run_id=old[3],starts_at=self.cur.now+timedelta(minutes=1),approval_expires_at=self.cur.now+timedelta(minutes=5))
        self.assertEqual(old,self.cur.row)
    def test_prior_round_offer_fails_post_insert_barrier(self):
        # Execute actual source function without importing unrelated provider modules.
        source=(Path(__file__).parents[1]/'nexus_adaptacao/family_pilot_pg.py').read_text()
        tree=ast.parse(source);fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_post_insert_deadline')
        namespace={'datetime':window.datetime,'_offer_now':lambda cur:self.now}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual post-insert source>','exec'),namespace)
        class Cursor:
            def execute(self,*args):pass
            def fetchone(self):return self.now-timedelta(seconds=5),self.now+timedelta(hours=2)
        cur=Cursor();cur.now=self.now
        offer={'created':(self.now-timedelta(seconds=10)).isoformat(),'expires':(self.now+timedelta(minutes=1)).isoformat()}
        self.assertEqual('offer_expired',namespace['_post_insert_deadline'](cur,'clinic',offer,enforce_window=True))
        offer['created']=self.now.isoformat()
        self.assertEqual('open',namespace['_post_insert_deadline'](cur,'clinic',offer,enforce_window=True))

    def test_prior_round_offer_cannot_select_or_confirm(self):
        source=(Path(__file__).parents[1]/'nexus_adaptacao/family_pilot_pg.py').read_text()
        tree=ast.parse(source);fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_offer_matches_current_window')
        namespace={'datetime':window.datetime}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual offer boundary source>','exec'),namespace)
        class Cursor:
            def execute(self,*args):pass
            def fetchone(self):return self.now,self.now+timedelta(hours=2)
        cur=Cursor();cur.now=self.now
        self.assertFalse(namespace['_offer_matches_current_window'](cur,'clinic',{'created':(self.now-timedelta(seconds=1)).isoformat()}))
        self.assertTrue(namespace['_offer_matches_current_window'](cur,'clinic',{'created':self.now.isoformat()}))
        # Both selection and confirmation invoke this helper.
        self.assertEqual(2,source.count('and not _offer_matches_current_window(cur, clinic, offer)'))

    def test_read_rejects_projection_mismatching_immutable_history(self):
        self.replace();self.cur.history[self.args['run_id']]=(self.cur.row[0],self.cur.row[1]+timedelta(seconds=1),7200)
        with self.assertRaises(PermissionError):window.locked_current_window(self.cur,'clinic-fixture')
