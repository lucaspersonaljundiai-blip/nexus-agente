"""Persisted-authenticated-record fixture -> real button producer/owner/journal.
NOT E2E authentication: AES/roster/delegation custody and PG are unexecuted.
The missing AES import is a test-only sentinel that raises if ever invoked.
"""
from pathlib import Path
import sys,types,unittest,json,copy,hashlib,struct,tempfile,zoneinfo
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
aes=types.ModuleType('cryptography.hazmat.primitives.ciphers.aead')
class UnexecutedAES:
    def __init__(self,*a,**k):raise AssertionError('Crypto custody NOT tested')
aes.AESGCM=UnexecutedAES
sys.modules[aes.__name__]=aes
from nexus_adaptacao import google_confirmed_create_owner_pg as owner
from nexus_adaptacao import google_create_origin_release as origin
from nexus_adaptacao import google_shared_occupancy_projection as projection
from nexus_adaptacao.family_pilot_pg import _offer_code,_digest
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG
from family_runtime import FamilyRuntime
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
from test_participant_create_pg import TestParticipantCreateProducer
from family_button_authority import FamilyButtonAuthority,_Owner
import test_family_calendar_write_pg as fixture

class ButtonRecordChain(unittest.TestCase):
    def test_persisted_button_to_hold_calendar_and_outbox_with_replay_rejected(self):
        tz=tempfile.TemporaryDirectory();self.addCleanup(tz.cleanup)
        Path(tz.name,'UTC').write_bytes(b'TZif\0'+b'\0'*15+struct.pack('>6I',0,0,0,0,1,4)+struct.pack('>lbb',0,0,0)+b'UTC\0')
        previous=zoneinfo.TZPATH;zoneinfo.reset_tzpath([tz.name]);self.addCleanup(zoneinfo.reset_tzpath,previous)
        f=fixture.JournalTests();f.setUp();self.addCleanup(f.doCleanups)
        now=f.now;deadline=now+timedelta(minutes=5);key=b'fictitious-family-key-00000000000000'
        sender='5'*12
        f.contact=_digest(key,'family_contact','clinic',sender)
        offer=dict(v=1,clinic='clinic',contact=f.contact,id='A'*32,created=now.isoformat(),
                   expires=deadline.isoformat(),ttl_seconds=300,options=[['slot','Fictitious']])
        raw=json.dumps(offer,sort_keys=True,separators=(',',':'))
        from dataclasses import replace
        f.binding=replace(f.binding,contact_digest=f.contact,offer_sha256=hashlib.sha256(raw.encode()).hexdigest())
        import sqlite3
        with sqlite3.connect(f.store.path) as db:
            db.execute('UPDATE nexus_family_pilot_bookings SET confirmation_offer_snapshot=?',(raw,))
            db.execute('UPDATE nexus_family_pilot_bookings SET contact_digest=?',(f.contact,))
            db.execute('UPDATE nexus_family_pilot_events SET sender_digest=?',(f.contact,))
        c=owner.ConfirmedCreate(f.intent,'operator','participant','account','service','slot','UTC','schedule','pending','stable')
        canonical=owner._canonical(c)
        p=object.__new__(TestParticipantCreateProducer);p.enabled=True
        expiry=now+timedelta(minutes=10)
        r=dict(command_json=canonical,sender_ref='sender-ref',clinic_id='clinic',channel_id='channel',
            policy_version='policy',execution_valid_until=expiry.isoformat(),valid_until=expiry.isoformat(),
            buffer_policy_revision='buffers',buffer_policy_digest='b'*64,occupancy_digest='c'*64)
        config=NS(content=NS(buffer_before_seconds=0,buffer_after_seconds=0,valid_until=expiry))
        grant=NS(purpose='calendar_create',clinic_id='clinic',calendar_id=f.intent.calendar_id,
            professional_id='professional',unit_id='unit',service_id='service',google_account='account',
            sponsor_operator_id='operator',credential_ref='d'*64,valid_until=expiry)
        p.execution_delegation=grant;p.configurations=Mock();p.configurations._clock=lambda:now
        p.configurations._reader._grant.return_value=(grant,now)
        principal=patch('nexus_adaptacao.google_service_delegation_pg._principal',return_value={'role_oid':7})
        principal.start();self.addCleanup(principal.stop)
        data={'claim':None,'proof':None}
        proof_reads=[]
        # Scripted PG boundary; all production owner/projection validation runs.
        original=f.store.connect
        class Cursor:
            def __init__(self,base):self.base=base;self.connection=NS(autocommit=False);self.rows=[];self.result=None;self.occupancy_locked=False
            def execute(self,sql,args=()):
                self.result=None;self.rows=[]
                if sql=='SHOW transaction_isolation':self.result=('read committed',)
                elif 'pg_advisory_xact_lock' in sql:self.occupancy_locked=True
                elif sql=='SELECT CLOCK_TIMESTAMP()':self.result=(now,)
                elif 'nextval' in sql:self.result=(1,)
                elif sql.startswith('SELECT consent_confirmed'):self.result=(True,'PAI')
                elif sql.startswith('SELECT confirmation_offer_snapshot'):self.result=(raw,)
                elif sql.startswith('INSERT INTO nexus_family_button_confirmations'):
                    if data['proof'] is not None:raise ValueError('unique confirmation')
                    data['proof']=(args[5],args[6],args[7],args[8],args[9],args[10],args[11],args[12])
                elif 'FROM nexus_family_button_confirmations' in sql:
                    # Model the documented INSERT/SELECT-only authority.
                    if any(lock in sql.upper() for lock in ('FOR UPDATE','FOR SHARE','FOR KEY SHARE','FOR NO KEY UPDATE')):
                        raise PermissionError('Proof custody does not grant UPDATE')
                    if sql.startswith('SELECT roster_id'):
                        if not self.occupancy_locked:raise AssertionError('Shared lock must precede proof read')
                        proof_reads.append(sql)
                    self.result=((data['proof'][4],) if sql.startswith('SELECT intent_fingerprint') else data['proof']) if data['proof'] else None
                elif sql.startswith('INSERT INTO trinity_test_booking_claim'):
                    if data['claim']:raise ValueError('unique hold')
                    keys=('clinic_id','booking_id','slot_key','confirmation_json','confirmation_ref','professional_id','starts_at','ends_at',
                        'buffer_before_seconds','buffer_after_seconds','execution_id','execution_fence','policy_version','execution_expires_at',
                        'buffer_policy_revision','buffer_policy_digest','occupancy_digest')
                    data['claim']=dict(zip(keys,args),schema_version=2,state='confirmed',event_id=None,
                        occupancy_version=2,occupancy_revision=1,occupancy_state='held',occupancy_release_json=None)
                elif 'FROM trinity_test_booking_claim' in sql:
                    keys=[s.strip().split('.')[-1] for s in sql.split('FROM')[0][7:].split(',')]
                    value=tuple(data['claim'][k] for k in keys) if data['claim'] else None
                    if 'LIMIT' in sql:self.rows=[value] if value else []
                    else:self.result=value
                elif 'morpheus_changes_v1' in sql:self.rows=[]
                elif sql.startswith('UPDATE trinity_test_booking_claim'):
                    expected=tuple(data['claim'][k] for k in origin._ORIGIN_COLUMNS)
                    if tuple(args[4:])!=expected:raise ValueError('owner CAS')
                    data['claim'].update(state=args[0],event_id=args[1]);self.result=(args[3],)
                else:
                    self.base.execute(sql,args);self.result=self.base.fetchone()
            def fetchone(self):return self.result
            def fetchmany(self,n):return self.rows[:n]
            @property
            def rowcount(self):return self.base.rowcount
            def close(self):self.base.close()
        @contextmanager
        def connect():
            before=copy.deepcopy(data)
            try:
                with original() as base:
                    yield NS(cursor=lambda:Cursor(base.cursor()))
            except BaseException:
                data.clear();data.update(before);raise
        def roster(cur,rid,*,family=False):
            holds=projection.read_create_occupancy_in_transaction(cur,clinic_id='clinic',professional_id='professional',enabled=True)
            return (1,'roster'),r,c,canonical,holds,config,now
        p._roster=roster
        a=FamilyButtonAuthority(p,digest_key=key,enabled=True)
        # Fixture represents the independently persisted authenticated receipt.
        receipt=dict(sender_ref='sender-ref',clinic='clinic',channel='channel',contact_digest=f.contact,received_at=now.isoformat(),
            event_digest=f.event,event=dict(input_kind='button_reply',body=_offer_code(offer,'slot','confirm',key)))
        a._open=Mock(return_value=receipt)
        own=_Owner(a,'roster','clinic',f.contact)
        @contextmanager
        def authority(binding):
            def check(cur,b):return own.check(cur,b)
            def verified_hook(method,flag):
                def call(cur,*args,**kw):
                    result=method(cur,*args,**kw)
                    setattr(cur.base,flag,True)
                    return result
                return call
            check.begin=verified_hook(own.begin,'_begun')
            check.prepare=verified_hook(own.prepare,'_prepared')
            check.claim=verified_hook(own.claim,'_claimed')
            check.finalize=verified_hook(own.finalize,'_finalized')
            check.reconcile=check
            yield check
        provider=FamilyCalendarProviderPG(connect,None,None,enabled=True)
        provider.write_authority=authority  # persisted mapping fixture; real owner above
        runtime=FamilyRuntime(provider=provider,grant_for_binding=lambda b:f.grant,clock=lambda:now,
            ingest_options=dict(clinic_id='clinic',digest_key=key,test_phone_number_id='12345',
                dsn='postgresql://unused',offer_ttl_seconds=300),app_secret=b'x'*32,
            clinic_phone_ids={'clinic':'12345'},sender_environment={},enabled=True,
            transport_factory=lambda grant:f.transport)
        journal=runtime.journal
        self.assertTrue(journal.prepare(f.binding).persisted)
        self.assertEqual('confirmed',data['claim']['state'])
        # Revoked current custody must block dispatch, preserving confirmed hold.
        p.configurations._reader._grant.side_effect=ValueError('revoked fixture')
        rejected=journal.process('clinic','operation')
        self.assertFalse(rejected.persisted);self.assertEqual([],f.calls)
        self.assertEqual('confirmed',data['claim']['state'])
        p.configurations._reader._grant.side_effect=None
        # A changed persisted button must never authorize execution.
        original_button=receipt['event']['body'];receipt['event']['body']='wrong-button'
        self.assertFalse(journal.process('clinic','operation').persisted)
        self.assertEqual([],f.calls);receipt['event']['body']=original_button
        def send_fixture(env,**kw):
            self.assertEqual(sender,kw['sender']);self.assertEqual(f.event,kw['event_digest'])
            self.assertEqual('queued',f.outbox()[0]);self.assertEqual('applied',data['claim']['state'])
            return {'status':'simulated-accepted'}
        with patch('family_runtime.send_prepared_reply_once',side_effect=send_fixture) as send:
            delivered=runtime.process('operation',sender=sender,send=True)
            send.assert_called_once()
        result=delivered['calendar']
        self.assertEqual({'status':'simulated-accepted'},delivered['delivery'])
        self.assertEqual(('applied',True,True),(result.state,result.persisted,result.confirmation_queued))
        self.assertEqual('applied',data['claim']['state']);self.assertEqual('queued',f.outbox()[0])
        self.assertEqual(['GET','POST'],f.calls)
        self.assertTrue(proof_reads, 'Exercise immutable proof reads without UPDATE rights')
        with self.assertRaises(ValueError):
            with connect() as conn:own.prepare(conn.cursor(),f.binding)

if __name__=='__main__':unittest.main()
