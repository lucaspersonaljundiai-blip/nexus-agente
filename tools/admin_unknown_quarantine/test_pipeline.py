"""Synthetic vertical sequence and durable-ledger model, NOT PostgreSQL/E2E.

Real plan builder and sequencing are used; individual operational steps are
deliberate doubles. No service, DB, OAuth or network call is made.
"""
import copy,json,unittest
from enum import IntEnum
from datetime import datetime,timedelta,timezone
from control_plane import RenderControlPlane
from recovery_pipeline import build_plan,_drive,execute_pipeline
from pipeline_ledger import PipelineLedger,ActionPermit,digest

def plan():
    c=RenderControlPlane(token='fixture',owner='owner',web='srv-web',worker='srv-worker',candidate_commit='a'*40,approved_python_executable='/usr/bin/python')
    m=dict(run_id='new-run',custodian_nonce='b'*64,approved_by='actor',code_hash='f712fd84d5c47c5c2f1410e14aa8078bd9b2d31cf5cf702591d1ea2d095057c1',deployment_ref='fixture',python_executable='/usr/bin/python')
    templates={'purpose':'MATERIALIZE_PLANNED_RECOVERY_CHILDREN','implementation_sha256':'e'*64,'allow_successor_authority':True,'allow_activation_authority':True,'successor':{'authority_id':'2'*64},'activation':{'authority_id':'3'*64}}
    return build_plan(control=c,old_run='old-run',new_run='new-run',close_id='1'*64,successor_id='2'*64,activation_id='3'*64,stop_authority_id='4'*64,child_authority_templates=templates,worker_manifest=m,readonly_worker_command='python -B private_maintenance/custodian_worker.py --manifest /tmp/old.json',start_before='2026-11-03T00:00:00+00:00',stop_by='2026-11-03T02:00:00+00:00',cancel=True,reschedule=True)

class Vertical:
    def __init__(self,p,fail=None):self.p=p;self.fail=fail;self.calls=[];self.state='UNKNOWN';self.ready=False;self.create=False;self.claim='old-consumed';self.old_claim=self.claim;self.started=False
    def run(self,step):
        self.calls.append(step)
        if step==self.fail:raise ConnectionError('Synthetic uncertain boundary')
        if step=='close':assert self.state=='UNKNOWN';self.state='CLOSED'
        elif step=='successor':assert self.state=='CLOSED';self.state='NEW_RUNNING_BLOCKED';self.claim=None
        elif step=='activate_policies':assert self.state=='NEW_RUNNING_BLOCKED' and not self.ready;self.create=True
        elif step=='worker_deploy':assert self.create and self.claim is None;self.claim='fresh-new-consumed';self.ready=True
        elif step=='ready':assert self.ready and self.claim!=self.old_claim
        elif step=='start':assert self.ready and self.create and self.claim!=self.old_claim;self.started=True
        elif step=='emergency_worker_suspend':self.ready=False
        elif step=='emergency_web_disable':self.started=False
        return {'ack':step}

class PipelineTests(unittest.TestCase):
    def test_vertical_old_unknown_to_legitimate_new_start(self):
        p=plan();s=Vertical(p);r=_drive(s,p)
        self.assertEqual(r['status'],'SUPERVISOR_STARTED_NOT_APPOINTMENT_PROOF');self.assertTrue(s.started)
        self.assertEqual(s.old_claim,'old-consumed');self.assertEqual(s.claim,'fresh-new-consumed')
        self.assertFalse(r['provider_booking_proven']);self.assertEqual(s.calls,p['order'])
    def test_every_boundary_failure_stops_forward_work_and_never_retries(self):
        p=plan()
        for i,boundary in enumerate(p['order']):
            with self.subTest(boundary=boundary):
                s=Vertical(p,boundary);r=_drive(s,p)
                self.assertEqual(r['status'],'HELD_NO_RETRY');self.assertFalse(r['shutdown_verified'])
                self.assertEqual(r['failed_step'],boundary)
                self.assertEqual(s.calls,p['order'][:i+1]+p['emergency_order'])
                self.assertEqual(s.calls.count(boundary),1);self.assertEqual(s.old_claim,'old-consumed')
    def test_configured_admission_precedes_policy_but_operation_flags_stay_off(self):
        p=plan();self.assertLess(p['order'].index('web_stage_deploy'),p['order'].index('activate_policies'))
        self.assertEqual(p['actions']['web_cancel']['value'],'0');self.assertEqual(p['actions']['web_reschedule']['value'],'0')
        self.assertLess(p['order'].index('ready'),p['order'].index('web_enable'))
    def test_default_off_and_untrusted_steps_rejected(self):
        with self.assertRaises(PermissionError):execute_pipeline(Vertical(plan()))
        with self.assertRaises(PermissionError):execute_pipeline(Vertical(plan()),execute=True)
    def test_manifest_and_plan_custodian_not_old(self):
        p=plan();m=json.loads(p['actions']['worker_manifest']['value'])
        self.assertEqual(m['run_id'],p['new_run']);self.assertNotEqual(m['run_id'],p['old_run'])

class ModelDB:
    def __init__(self,p):self.plan=p;self.events=[];self.revoked=False;self.deadline=datetime.now(timezone.utc)+timedelta(minutes=1);self.stop_deadline=self.deadline;self.queries=[];self.fail_ack=False;self.revoke_after_intent=False;self.stop_after_intent=False
    def connect(self):return ModelConnection(self)
class ModelConnection:
    autocommit=False
    def __init__(self,db):
        class Status(IntEnum):IDLE=0
        self.db=db;self.pending=[];self.info=type('Info',(),{'transaction_status':Status.IDLE})();self.closed=False
    def cursor(self):return ModelCursor(self)
    def commit(self):
        self.db.events.extend(self.pending)
        if self.db.revoke_after_intent and any(e[2]=='INTENT' for e in self.pending):self.db.revoked=True
        if self.db.stop_after_intent and any(e[2]=='INTENT' and e[4]=='RECOVER_AND_START_DISTINCT_CONTEXT' for e in self.pending):
            self.db.events.append(('stop',2,'INTENT',self.db.plan['stop_authority_id'],'STOP_ONLY',digest('stop')))
        self.pending=[]
    def rollback(self):self.pending=[]
    def close(self):self.closed=True
class ModelCursor:
    def __init__(self,c):self.c=c;self.rows=[]
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def execute(self,q,args=None):
        db=self.c.db;self.rows=[];db.queries.append((q,args))
        if q=='SELECT current_user,session_user':self.rows=[('owner','owner')]
        elif q=='SHOW transaction_isolation':self.rows=[('read committed',)]
        elif q.startswith('SELECT c.relowner='):self.rows=[(True,False,False)]
        elif q.startswith('SELECT payload,valid_until'):
            stop=args[0]==db.plan.get('stop_authority_id')
            self.rows=[({'action':'STOP_ONLY' if stop else 'RECOVER_AND_START_DISTINCT_CONTEXT','plan':db.plan,'implementation_sha256':'c'*64},db.stop_deadline if stop else db.deadline,False if stop else db.revoked)]
        elif q=='SELECT clock_timestamp()':self.rows=[(datetime.now(timezone.utc),)]
        elif q.startswith('SELECT authority_id'):self.rows=[(args[0],)]
        elif q.startswith('SELECT NOT EXISTS'):self.rows=[(not any(e[3:5]==args for e in db.events if e[2]=='INTENT'),)]
        elif q.startswith('SELECT phase'):self.rows=[(e[0],) for e in sorted(db.events,key=lambda x:x[1]) if e[2]=='ACK' and e[3:5]==args]
        elif q.startswith('INSERT INTO'):
            kind='INTENT' if '.attempts(' in q else 'ACK';authority,purpose,step,index,sha=args
            if kind=='ACK' and db.fail_ack:raise ConnectionError('Synthetic ACK persistence failure')
            if any(e[0]==step and e[2]==kind and e[3]==authority for e in db.events+self.c.pending):raise PermissionError('Duplicate durable step')
            self.c.pending.append((step,index,kind,authority,purpose,sha))
        else:raise AssertionError(q)
        return self
    def fetchone(self):return self.rows.pop(0) if self.rows else None
    def fetchall(self):r=self.rows;self.rows=[];return r

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.p={'order':['one','two'],'step_digests':{'one':digest(1),'two':digest(2)}};self.db=ModelDB(self.p)
        self.ledger=PipelineLedger(connect=self.db.connect,owner='owner',runtime_role='runtime',pipeline_id='a'*64,plan=self.p,implementation_sha256='c'*64,execute=True)
    def test_durable_intent_and_ack_replay_denied_new_permit(self):
        calls=[];self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append(1) or {'ok':True})
        with self.assertRaises(PermissionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append(2))
        self.assertEqual(calls,[1]);self.assertEqual(len(self.db.events),2)
    def test_lost_ack_never_replays_effect(self):
        self.db.fail_ack=True;calls=[]
        with self.assertRaises(ConnectionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append(1) or {})
        self.db.fail_ack=False
        with self.assertRaises(PermissionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append(2))
        self.assertEqual(calls,[1]);self.assertEqual(self.db.events,[('one',0,'INTENT','a'*64,'RECOVER_AND_START_DISTINCT_CONTEXT',digest(1))])
    def test_revocation_expiry_wrong_hash_order_prevent_effect(self):
        for reason in ('revoked','expired','order','hash'):
            self.setUp();calls=[]
            if reason=='revoked':self.db.revoked=True
            if reason=='expired':self.db.deadline=datetime.now(timezone.utc)-timedelta(seconds=1)
            step='two' if reason=='order' else 'one';h='0'*64 if reason=='hash' else self.p['step_digests'][step]
            with self.assertRaises(PermissionError):self.ledger.permit(step,h).execute(h,lambda:calls.append(1))
            self.assertEqual(calls,[])
    def test_permit_cannot_be_constructed_by_payload(self):
        with self.assertRaises(PermissionError):ActionPermit(object(),self.ledger,'one',digest(1))
    def test_revoked_after_durable_intent_prevents_send_and_preserves_hold(self):
        self.db.revoke_after_intent=True;calls=[]
        with self.assertRaises(PermissionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append(1))
        self.assertEqual(calls,[]);self.assertEqual(self.db.events,[('one',0,'INTENT','a'*64,'RECOVER_AND_START_DISTINCT_CONTEXT',digest(1))])
    def test_worker_entrypoint_default_off_before_any_env_or_io(self):
        from worker_launch import main
        with self.assertRaisesRegex(PermissionError,'disabled'):main()
    def test_separate_stop_authority_survives_main_revocation_without_grant_bypass(self):
        self.p.update(emergency_order=['stop'],stop_authority_id='b'*64,cleanup_until=(datetime.now(timezone.utc)+timedelta(seconds=20)).isoformat())
        self.p['step_digests']['stop']=digest('stop');self.db.revoked=True;calls=[]
        self.ledger.permit('stop',digest('stop')).execute(digest('stop'),lambda:calls.append('stop') or {})
        self.assertEqual(calls,['stop'])
        with self.assertRaises(PermissionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append('start'))
        self.assertEqual(calls,['stop'])

    def test_stop_records_under_stop_authority_and_blocks_forward_after_restore(self):
        self.p.update(emergency_order=['stop'],stop_authority_id='b'*64,cleanup_until=(datetime.now(timezone.utc)+timedelta(seconds=20)).isoformat())
        self.p['step_digests']['stop']=digest('stop')
        self.ledger.permit('stop',digest('stop')).execute(digest('stop'),lambda:{'stopped':True})
        self.assertTrue(all(e[3:5]==('b'*64,'STOP_ONLY') for e in self.db.events))
        with self.assertRaises(PermissionError):self.ledger.permit('one',digest(1)).execute(digest(1),lambda:{})
        self.assertEqual(len(self.db.events),2)
    def test_sql_uses_only_three_tables_and_purpose_filters(self):
        self.ledger.permit('one',digest(1)).execute(digest(1),lambda:{})
        for query,args in self.db.queries:
            self.assertNotIn('nexus_pilot_refresh_v1',query)
            if query.startswith('SELECT') and 'FROM nexus_admin_recovery_v1.' in query:
                self.assertIn('purpose=%s',query)
        self.assertTrue(any('.attempts(' in q for q,a in self.db.queries))
        self.assertTrue(any('.audit(' in q for q,a in self.db.queries))

    def test_stop_between_intent_commit_and_send_prevents_effect(self):
        self.p.update(emergency_order=['stop'],stop_authority_id='b'*64,cleanup_until=(datetime.now(timezone.utc)+timedelta(seconds=20)).isoformat())
        self.p['step_digests']['stop']=digest('stop');self.db.stop_after_intent=True;calls=[]
        with self.assertRaisesRegex(PermissionError,'STOP admitted before send'):
            self.ledger.permit('one',digest(1)).execute(digest(1),lambda:calls.append('effect'))
        self.assertEqual(calls,[])
        self.assertEqual([e[2] for e in self.db.events],['INTENT','INTENT'])

if __name__=='__main__':unittest.main()
