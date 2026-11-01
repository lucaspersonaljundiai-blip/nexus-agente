"""Actual integration/claim/candidate/finalizer/projection with scripted SQL/HTTP.
Not real PostgreSQL, concurrency proof or provider execution.
"""
import json,unittest
from copy import deepcopy
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_family_reschedule_integration_v3 as prior
from nexus_adaptacao import family_cancel_integration_pg as integration
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao import google_shared_occupancy_projection as projection
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,ProjectionV3Rejected

class Cursor(prior.Cursor):
 def execute(self,sql,args=()):
  o=self.owner
  if sql.startswith('SELECT occupancy_release_json'):
   self.result=(o.origin['occupancy_release_json'],)
  elif sql.startswith('SELECT confirmation_event FROM'):
   c=o.confirmations.get(args[2]);self.result=(c[3],)if c else None
  elif sql.startswith('INSERT INTO nexus_family_cancel_confirmations'):
   clinic,contact,revision,challenge,snapshot,event,expires=args
   assert (clinic,contact,revision)==('clinic',o.contact,1)
   assert o.confirmations.get(revision) is None or o.confirmations[revision][3]is None
   o.confirm=[challenge,snapshot,expires,None,None,None];o.confirmations[revision]=o.confirm
  elif sql.startswith('SELECT challenge,snapshot_json'):
   c=o.confirmations[max(o.confirmations)]if args==('clinic',o.contact)else None
   self.result=tuple(c[:4])if c else None
  elif sql.startswith('UPDATE nexus_family_cancel_confirmations'):
   event,digest,op,clinic,contact,revision,challenge=args;c=o.confirmations.get(revision)
   self.rowcount=1 if c and c[0]==challenge and c[3]is None else 0
   if self.rowcount:c[3:]=[event,digest,op]
  elif sql.startswith('SELECT snapshot_json,confirmation_event'):
   cs=[c for c in o.confirmations.values()if c[5]==args[2]]
   self.result=(cs[0][1],cs[0][3],cs[0][4],cs[0][2],cs[0][0])if len(cs)==1 else None
  elif sql.startswith('SELECT j.binding_json'):
   super().execute(sql,args)
   if self.result:
    r=list(self.result);r[3]='"etag"';self.result=tuple(r) # immutable CREATE journal ETag
  elif sql.startswith('SELECT operation_id FROM morpheus_changes_v1.operations'):
   self.result=(args[1],)if args[1]in {o.first_op['operation_id'],o.op.get('operation_id')}else None
  elif sql.startswith('SELECT '+','.join(projection._OP)+' FROM'):
   self.rows=[tuple(r[k]for k in projection._OP)for r in (o.first_op,o.op)if r]
  elif sql.startswith('SELECT e.operation_id'):
   self.rows=[tuple(r[k]for k in projection._EVENT)for r in (o.first_event,o.applied|{'operation_id':o.op['operation_id']}if o.applied else {})if r]
  elif sql.startswith('UPDATE morpheus_changes_v1.bookings SET active='):
   names=[p.split('=')[0]for p in sql.split(' SET ',1)[1].split(' WHERE ',1)[0].split(',')]
   vals=args[:len(names)];raw=args[len(names)+2:]
   assert tuple(raw)==tuple(o.book[k]for k in hook._BOOK_COLUMNS)
   o.book.update(dict(zip(names,vals)));self.result=(o.book['revision'],)
  elif sql.startswith('INSERT INTO morpheus_changes_v1.applied_events'):
   if o.fail_event:raise OSError('synthetic receipt failure')
   clinic,op,bid,event,digest,fp=args
   o.applied=dict(booking=bid,revision=2,event=event,resulting_etag=None,source_booking_revision=1,source_occupancy_digest=digest,result_occupancy_digest=None,occupancy_fingerprint=fp)
   self.event=o.applied;self.result=(2,)
  elif sql.startswith('UPDATE trinity_test_booking_claim'):
   raise AssertionError('Original CREATE must NEVER be rewritten by second cancellation')
  elif sql.startswith('DELETE FROM nexus_family_cancel_confirmations'):
   revision=args[2];c=o.confirmations[revision];assert c[3]is None
   del o.confirmations[revision];self.rowcount=1
  else:super().execute(sql,args)

class Tests(unittest.TestCase):
 def setUp(self):
  self.r=prior.RescheduleTests();self.r.setUp();self.addCleanup(self.r.doCleanups)
  f=self.f=self.r.f;self.r.confirm();self.assertEqual(f.run_cancel().state,'applied')
  f.first_op=deepcopy(f.op);f.first_event=dict(f.applied,operation_id=f.op['operation_id'])
  f.first_confirm=deepcopy(f.confirm);f.confirmations={0:f.confirm};f.first_source=deepcopy(f.source)
  self.saved=deepcopy((f.origin,f.first_op,f.first_event,f.first_confirm,f.binding))
  f.op={};f.applied={};f.source=('',None,'none');f.confirm=None;f.etag='"new"';f.fail_event=False
  f.engine.factory=self.r.default_policy;f.connect=self.connect;f.http=[];f.sql=[]
 @contextmanager
 def connect(self):
  f=self.f;before=deepcopy((f.origin,f.book,f.op,f.applied,f.source,f.confirm,f.confirmations))
  try:yield NS(cursor=lambda:Cursor(f))
  except Exception:
   f.origin,f.book,f.op,f.applied,f.source,f.confirm,f.confirmations=before;raise
  f.commits+=1
  if f.commits==f.fail_commit:raise OSError('lost commit ACK')
 def confirm(self):
  _,plan,_=self.f.turn('CANCELAR',event='d'*64)
  self.assertIn(self.f.book['starts'].isoformat(timespec='microseconds'),plan['interactive']['body']['text'])
  button=plan['interactive']['action']['buttons'][0]['reply']['id']
  self.f.turn(button,'button_reply','f'*64);return button
 def holds(self):return read_occupancy_v3_in_transaction(Cursor(self.f),clinic_id='clinic',professional_id='professional',enabled=True)
 def unchanged_origin(self):
  self.assertEqual(self.saved,(self.f.origin,self.f.first_op,self.f.first_event,self.f.confirmations[0],self.f.binding))
 def test_cancel_current_after_move_full_pipeline(self):
  self.confirm();result=self.f.run_cancel()
  self.assertEqual(result,integration.CancelProgress('applied',True,True))
  self.assertEqual(self.f.http,['GET','DELETE']);self.assertEqual(self.f.book['revision'],2)
  self.assertFalse(self.f.book['active']);self.assertEqual(self.holds(),());self.unchanged_origin()
  self.assertEqual(self.f.applied['source_booking_revision'],1)
  self.assertIn('Cancelamento',self.f.source[0])
  recovered=self.f.engine.recover(clinic='clinic',contact=self.f.contact,operation=self.f.confirm[5])
  self.assertEqual(recovered.state,'applied')
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required');self.assertEqual(self.f.http,['GET','DELETE'])
 def test_second_move_stays_denied_without_provider_or_new_confirmation(self):
  with self.assertRaises(PermissionError):self.f.turn('REMARCAR')
  self.assertEqual(self.f.http,[]);self.assertEqual(set(self.f.confirmations),{0});self.unchanged_origin()
 def test_old_button_cannot_consume_new_revision(self):
  _,plan,_=self.f.turn('CANCELAR',event='d'*64)
  old=self.r.button;answer,_,pending=self.f.turn(old,'button_reply','f'*64)
  self.assertIn('nao vale',answer);self.assertFalse(pending);self.assertIsNone(self.f.confirm[3])
  self.assertEqual(self.f.http,[]);self.unchanged_origin()
 def test_changed_current_etag_or_patient_fails_before_provider(self):
  self.confirm();self.f.book['etag']='"foreign"'
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required');self.assertEqual(self.f.http,[])
  self.unchanged_origin()
 def test_delete_unknown_keeps_destination_and_does_not_replay(self):
  self.confirm();self.f.timeout=True
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
  self.assertTrue(self.f.book['active']);self.assertEqual(self.f.book['revision'],1)
  self.assertEqual(len(self.holds()),1);self.unchanged_origin()
  calls=list(self.f.http);self.f.run_cancel();self.assertEqual(self.f.http,calls)
 def test_final_commit_lost_ack_recovery_no_second_delete(self):
  self.confirm();self.f.fail_commit=self.f.commits+6
  # Existing pipeline transaction count may grow; force ACK loss exactly after receipt2.
  original=self.f.engine.provider.connect
  @contextmanager
  def lost_after_receipt():
   with original() as c:yield c
   if self.f.applied:raise OSError('lost final ACK')
  self.f.engine.provider.connect=lost_after_receipt
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
  self.assertEqual(self.f.book['revision'],2);self.assertEqual(self.holds(),());self.unchanged_origin()
 def test_receipt_failure_rolls_back_current_cancellation_not_prior_history(self):
  self.confirm();self.f.fail_event=True
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
  self.assertTrue(self.f.book['active']);self.assertEqual(self.f.book['revision'],1);self.assertEqual(len(self.holds()),1)
  self.assertFalse(self.f.applied);self.unchanged_origin()
 def test_missing_first_receipt_blocks_claim(self):
  self.confirm();self.f.first_event['occupancy_fingerprint']='0'*64
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required');self.assertEqual(self.f.http,[])
 def test_wrong_delete_receipt_does_not_release_destination(self):
  self.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
  self.f.applied['source_occupancy_digest']='0'*64
  with self.assertRaises(ProjectionV3Rejected):self.holds()
 def test_provider_get_etag_mismatch_never_deletes(self):
  self.confirm();self.f.etag='"different-provider-etag"'
  self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
  self.assertEqual(self.f.http,['GET']);self.assertTrue(self.f.book['active']);self.assertEqual(len(self.holds()),1);self.unchanged_origin()
 def test_consent_revoked_or_foreign_contact_never_reaches_provider(self):
  self.confirm();self.f.consent=False
  with self.assertRaises(PermissionError):self.f.run_cancel()
  self.assertEqual(self.f.http,[])
  self.f.consent=True
  with self.assertRaises(PermissionError):self.f.engine.run_once(clinic='foreign',contact=self.f.contact,operation=self.f.confirm[5])
  with self.assertRaises(PermissionError):self.f.engine.run_once(clinic='clinic',contact='0'*64,operation=self.f.confirm[5])
  self.assertEqual(self.f.http,[]);self.unchanged_origin()
 def test_run_closed_after_confirmation_never_reaches_provider(self):
  from datetime import timedelta
  f=self.f;f.engine.run_window_required=True
  window=dict(duration_seconds=7200,run_id='approved-run',opens_at=f.now-timedelta(hours=1),closes_at=f.now+timedelta(hours=1),database_now=f.now)
  with patch('nexus_adaptacao.family_pilot_window.locked_current_window',return_value=window):
   self.confirm();window['database_now']=window['closes_at']
   with self.assertRaises(PermissionError):f.run_cancel()
  self.assertEqual(f.http,[]);self.unchanged_origin()
 def test_unconfirmed_back_keeps_revision_zero_confirmation(self):
  _,plan,_=self.f.turn('CANCELAR',event='d'*64)
  back=plan['interactive']['action']['buttons'][1]['reply']['id']
  answer,_,pending=self.f.turn(back,'button_reply','f'*64)
  self.assertEqual(answer,'Agendamento mantido.');self.assertFalse(pending)
  self.assertEqual(set(self.f.confirmations),{0});self.unchanged_origin()
 def test_corrupt_second_receipt_revision_or_extra_operation_fail_closed(self):
  self.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
  self.f.applied['revision']=True
  with self.assertRaises(ProjectionV3Rejected):self.holds()
  self.f.applied['revision']=2;self.f.op['operation']='reschedule'
  with self.assertRaises(ProjectionV3Rejected):self.holds()
if __name__=='__main__':unittest.main()
