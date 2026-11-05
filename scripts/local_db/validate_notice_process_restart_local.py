"""Real termination of a test child; exclusive PostgreSQL, fictional providers.

The parent owns database cleanup. DSN is passed only by multiprocessing's private
spawn IPC, never command arguments, checkpoint JSON or output. This proves manual
signed redelivery after a WSGI ACK; it does not promise Meta will redeliver.
"""
import argparse
from datetime import datetime
import json
import multiprocessing
import os
from pathlib import Path
import signal
from threading import Event
from unittest.mock import patch

from ephemeral_local import checked_dsn, ephemeral_database, exclusive_name, maintenance
from synthetic_calendar_authority import prepared_synthetic_authority, mount_synthetic_authority
from validate_calendar_local import journey, validate_process_checkpoint, p, KEY, CLINIC, PHONE, PATIENT
from validate_professional_notice_local import validate_checks

MAX_MESSAGE=270000
RESTART_CHECKS=frozenset({
 'fresh_process_local_host_and_empty_handoff',
 'authenticated_start_csrf_and_session_real_pg','authenticated_stop_consumer_terminated',
 'supervised_consumer_completed_signed_journey',
 'unclaimed_notice_boundary_failure_preserves_patient_confirmation',
 'notice_recovery_default_off_has_no_effects',
 'signed_redelivery_recovers_only_unclaimed_professional_notice',
 'notice_recovery_does_not_repeat_google_or_patient',
 'notice_recovery_enabled_replay_does_not_repeat_attempt',
})


def _send(pipe,value):
 payload=json.dumps(value,sort_keys=True,separators=(',',':')).encode()
 if len(payload)>MAX_MESSAGE:raise ValueError('IPC message too large')
 pipe.send_bytes(payload)


def _receive(pipe,kind):
 if not pipe.poll(45):raise RuntimeError('Test child timed out')
 value=json.loads(pipe.recv_bytes(MAX_MESSAGE))
 if type(value) is not dict or value.get('kind')!=kind:raise RuntimeError('Unexpected child result')
 if kind=='checkpoint':
  if set(value)!={'kind','data'}:raise RuntimeError('Unexpected checkpoint fields')
  return validate_process_checkpoint(value['data'])
 if (set(value)!={'kind','pid','checks'} or type(value['pid']) is not int
     or value['pid']<=0):raise RuntimeError('Unexpected result fields')
 validate_checks(value['checks'])
 if not RESTART_CHECKS.issubset(value['checks']):raise RuntimeError('Restart evidence incomplete')
 return value


def _child(dsn,database,material,pipe,checkpoint):
 """Spawn target: builds every runtime object anew, never owns DB cleanup."""
 try:
  exclusive_name(database);checked_dsn(dsn,database)
  if checkpoint is not None:validate_process_checkpoint(checkpoint)
  # psycopg uses libpq to the guarded loopback DSN. Python external I/O is denied.
  with patch('socket.socket',side_effect=AssertionError('External network forbidden')), \
       patch('socket.create_connection',side_effect=AssertionError('External network forbidden')):
   provider,calls,connect,snapshot,policies,vault=mount_synthetic_authority(dsn,database,material)
   def boundary(value):
    _send(pipe,dict(kind='checkpoint',data=validate_process_checkpoint(value)))
    # Only the parent can release this boundary, by terminating this owned child.
    Event().wait(60)
    raise RuntimeError('Test child was not terminated at boundary')
   checks=journey(dsn,database,provider,connect,calls,snapshot,policies,vault,
    professional_notice=True,supervised=True,notice_recovery=True,
    process_checkpoint=boundary if checkpoint is None else None,resume_checkpoint=checkpoint)
   if checkpoint is None:raise RuntimeError('First child unexpectedly survived boundary')
   _send(pipe,dict(kind='result',pid=os.getpid(),checks=checks))
 except BaseException as exc:
  try:_send(pipe,dict(kind='error',error_type=type(exc).__name__))
  except BaseException:pass
  raise SystemExit(1) from None
 finally:pipe.close()


def _finish_owned(process):
 """Never enumerate/kill services. Wait for this exact child before DB cleanup."""
 if process.pid is None:return
 if process.is_alive():process.terminate()
 # A stuck owned child keeps the parent here and retains the DB; no FORCE/drop.
 process.join()
 if process.is_alive() or process.exitcode is None:raise RuntimeError('Owned child still alive')


def _durable_snapshot(dsn,database,checkpoint,*,notice_count):
 exclusive_name(database);checked_dsn(dsn,database);validate_process_checkpoint(checkpoint)
 import psycopg
 parsed=p._parse(checkpoint['confirm'].encode(),phone_id=PHONE)
 source=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
 contact=p._digest(KEY,'family_contact',CLINIC,PATIENT)
 with psycopg.connect(dsn,connect_timeout=5,options='-c statement_timeout=10000 -c lock_timeout=3000') as conn:
  rows=conn.execute('''SELECT j.binding_json,j.state,j.event_id,j.etag,
   b.confirmation_offer_snapshot,e.delivery_state,e.reply_text,e.reply_payload,j.operation_id
   FROM nexus_family_calendar_writes j
   JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
    AND b.contact_digest=j.contact_digest AND b.slot_id=j.slot_id
    AND b.confirmation_event_digest=j.source_event_digest
   JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
    AND e.event_digest=j.source_event_digest AND e.sender_digest=j.contact_digest
   JOIN nexus_family_reply_refs r ON r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
   WHERE j.clinic_id=%s AND j.contact_digest=%s AND j.source_event_digest=%s''',
   (CLINIC,contact,source)).fetchall()
  if (len(rows)!=1 or rows[0][1]!='applied' or rows[0][5]!='accepted'
      or rows[0][7] is not None):raise RuntimeError('Committed patient boundary missing')
  offer=json.loads(rows[0][4]);now=conn.execute('SELECT CLOCK_TIMESTAMP()').fetchone()[0]
  if not now<datetime.fromisoformat(offer['expires']):raise RuntimeError('Original offer expired')
  if (conn.execute('SELECT count(*) FROM nexus_family_pilot_bookings').fetchone()!=(1,)
      or conn.execute('SELECT count(*) FROM nexus_family_calendar_writes').fetchone()!=(1,)
      or conn.execute("SELECT count(*) FROM trinity_test_booking_claim WHERE state='applied' AND occupancy_state='held'").fetchone()!=(1,)
      or conn.execute("SELECT count(*) FROM nexus_family_pilot_events WHERE delivery_state='accepted' AND reply_text LIKE 'Agendamento de teste confirmado%'").fetchone()!=(1,)
      or conn.execute('SELECT count(*) FROM nexus_operator_whatsapp_attempts').fetchone()!=(notice_count,)):
   raise RuntimeError('Durable boundary counts changed')
  if notice_count and conn.execute("SELECT count(*) FROM nexus_operator_whatsapp_attempts WHERE state='accepted' AND provider_digest IS NOT NULL").fetchone()!=(1,):
   raise RuntimeError('Professional attempt not accepted')
  window=conn.execute('''SELECT w.active_run_id,w.opens_at,w.closes_at,w.duration_seconds,
   h.opens_at,h.closes_at,h.duration_seconds FROM nexus_family_pilot_window w
   JOIN nexus_family_pilot_window_history h ON h.clinic_id=w.clinic_id AND h.run_id=w.active_run_id
   WHERE w.clinic_id=%s''',(CLINIC,)).fetchall()
  if (len(window)!=1 or window[0][0]!='synthetic-replay-run' or window[0][3]!=7200
      or window[0][1:4]!=window[0][4:7] or not window[0][1]<=now<window[0][2]
      or not rows[0][8]):raise RuntimeError('Original run evidence missing')
  if notice_count and conn.execute("SELECT count(*) FROM nexus_operator_whatsapp_receipts WHERE provider_state='delivered'").fetchone()!=(1,):
   raise RuntimeError('Professional receipt evidence missing')
  return rows[0],window[0]


def run_restart(private_dsn,*,context=None):
 checked_dsn(private_dsn,'nexus_pilot_local')
 ctx=context or multiprocessing.get_context('spawn')
 if ctx.get_start_method()!='spawn':raise ValueError('Fresh spawned children required')
 children=[];pipes=[]
 with ephemeral_database(private_dsn) as (dsn,database):
  with prepared_synthetic_authority(dsn,database,changes=True) as material:
   try:
    def launch(checkpoint):
     receiver,sender=ctx.Pipe(duplex=False);pipes.append(receiver)
     child=ctx.Process(target=_child,args=(dsn,database,material,sender,checkpoint),daemon=False)
     children.append(child)
     try:child.start()
     finally:sender.close()
     return child,receiver
    first,first_pipe=launch(None)
    checkpoint=_receive(first_pipe,'checkpoint')
    if checkpoint['pid']!=first.pid or first.pid==os.getpid():raise RuntimeError('First child identity mismatch')
    before=_durable_snapshot(dsn,database,checkpoint,notice_count=0)
    _finish_owned(first)
    if first.exitcode!=-signal.SIGTERM:raise RuntimeError('Expected owned child termination not observed')
    if _durable_snapshot(dsn,database,checkpoint,notice_count=0)!=before:
     raise RuntimeError('Committed state changed on process termination')
    second,second_pipe=launch(checkpoint)
    result=_receive(second_pipe,'result')
    second.join(10)
    if (second.is_alive() or second.exitcode!=0 or result['pid']!=second.pid
        or second.pid in (os.getpid(),first.pid)):raise RuntimeError('Fresh child completion not observed')
    if _durable_snapshot(dsn,database,checkpoint,notice_count=1)!=before:
     raise RuntimeError('Booking/patient state changed during notice recovery')
    checks=result['checks']|dict(real_owned_child_terminated=True,
     committed_patient_boundary_survived_process_exit=True,new_process_rebuilt_host=True,
     wsgi_ack_observed_before_child_termination=checkpoint['ack_observed'],
     original_offer_and_booking_unchanged=True,same_run_and_operation_preserved=True,
     one_patient_confirmation_one_professional_notice=True)
   finally:
    for child in children:_finish_owned(child)
    for pipe in pipes:pipe.close()
 if maintenance("SELECT count(*) FROM pg_database WHERE datname='"+database+"';")!='0':
  raise RuntimeError('Disposable database retained')
 return dict(checks=checks,sql='REAL_POSTGRESQL',google_and_meta='SIMULATED',
  professional_before_termination=dict(state='REQUIRES_RECONCILIATION',attempts=0,delivery_confirmed=False),
  professional_after_recovery=dict(state='PROVIDER_ACCEPTED_WITH_DURABLE_REF',attempts=1,
   delivery_confirmed_after_signed_receipt=True),
  authority='SYNTHETIC_FIXTURES',real_child_process_termination=True,
  exclusive_database_removed=True,persistent_database_written=False,
  real_provider_calls=0,real_integrated_acceptance=False,
  ingress_transport='IN_PROCESS_WSGI',
  limitations=['manual_signed_redelivery_not_guaranteed_by_meta','original_offer_ttl_preserved',
   'synthetic_authority_and_providers','test_children_only_not_production_service_restart',
   'wsgi_ack_observation_not_network_delivery_proof'])


def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--config',type=Path,default=Path('/home/lucas/.config/nexus/pilot.json'))
 args=parser.parse_args()
 cfg=json.loads(args.config.read_text())
 print(json.dumps(run_restart(cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']),sort_keys=True))


if __name__=='__main__':
 try:main()
 except Exception as exc:
  print(json.dumps(dict(pass_result=False,error_type=type(exc).__name__)))
  raise SystemExit(1) from None
