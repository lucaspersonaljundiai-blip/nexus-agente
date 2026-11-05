"""Concrete protected repos/provider/owner/journal; synthetic AEAD + DBAPI, not PG locks."""
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace
import hashlib, json, unittest
import test_operator_pilot_scope_pg as protected
from nexus_adaptacao import google_shared_occupancy_projection as old
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG,_json,_sha
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG,_encode
from nexus_adaptacao.calendar_write_candidate import WriteOutcome
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.google_create_origin_release import _ORIGIN_COLUMNS
from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key
from nexus_adaptacao.pilot_shared_create_authority_pg import PilotSharedCreateAuthorityPG,SharedCreateRejected

class Cursor(protected.Cursor):
    def __init__(self,t):
        super().__init__(t.p);self.owner=t;self.connection=SimpleNamespace(autocommit=False)
        self.locked=False;self.rows=[];self.rowcount=0;self.trace=[]
    def execute(self,sql,args=()):
        self.trace.append((sql,args));self.rowcount=0;t=self.owner
        if 'FOR UPDATE' in sql or sql.startswith(('INSERT','UPDATE')):assert self.locked,'row lock before common lock'
        if 'pg_advisory_xact_lock' in sql:
            assert args==(occupancy_lock_key('nexus-piloto','professional'),);self.locked=True
        elif sql.startswith('SELECT consent_confirmed'):self.result=t.contact
        elif 'FROM nexus_family_pilot_bookings b JOIN' in sql:self.result=t.source
        elif 'FROM nexus_family_calendar_revalidations' in sql:
            self.result=((t.offer['id'],t.binding.intent.fingerprint) if sql.startswith('SELECT offer_id')
                         else (t.selected,t.binding.intent.fingerprint)) if t.revalidation else None
        elif 'FROM nexus_family_calendar_configurations' in sql:self.result=(_json(asdict(t.config)),)
        elif 'FROM nexus_family_calendar_evidence' in sql:
            self.result=(t.config_sha,) if sql.startswith('SELECT configuration_sha') else t.evidence
        elif 'FROM trinity_test_booking_claim' in sql:
            if 'FOR UPDATE' in sql:
                r=t.creates.get(args[1]);self.result=None if r is None else tuple(r[k] for k in _ORIGIN_COLUMNS)
            else:self.rows=[tuple(r[k] for k in old._CREATE) for r in t.creates.values()]
        elif 'FROM morpheus_changes_v1.' in sql:self.rows=[]
        elif sql.startswith('INSERT INTO trinity_test_booking_claim'):
            columns=sql.split('(',1)[1].split(')',1)[0].split(',')
            r={'event_id':None,'occupancy_release_json':None,**dict(zip(columns,args))}
            if getattr(t,'invalid_initial_default',False):r['event_id']='unexpected-default'
            assert r['booking_id'] not in t.creates
            t.creates[r['booking_id']]=r;self.rowcount=1
        elif sql.startswith('UPDATE trinity_test_booking_claim'):
            state,event,clinic,bid,*observed=args;r=t.creates[bid]
            if t.cas_failure or tuple(r[k] for k in _ORIGIN_COLUMNS)!=tuple(observed):self.result=None
            else:r.update(state=state,event_id=event);self.result=(bid,)
        elif 'FROM nexus_family_calendar_writes' in sql:self.result=t.journal
        elif sql.startswith('INSERT INTO nexus_family_calendar_writes'):
            t.journal=(args[6],'staged',0,None,None);self.rowcount=1
        else:super().execute(sql,args)
    def fetchmany(self,n):return self.rows[:n]
    def close(self):pass

class Tests(unittest.TestCase):
    def setUp(self):
        self.p=protected.Tests('runTest');self.p.setUp();self.addCleanup(self.p.doCleanups)
        self.creates={};self.journal=None;self.contact=(True,'PAI');self.revalidation=True;self.cas_failure=False
        self.config=self.p.configs.load_configuration(protected.Cursor(self.p),'nexus-piloto')
        self.owner=PilotSharedCreateAuthorityPG(configurations=self.p.configs,enabled=True)
        self.provider=FamilyCalendarProviderPG(lambda:None,self.p.configs.load_configuration,
            self.p.configs.authenticate_configuration,self.owner,enabled=True)
        self.writer=FamilyCalendarWritePG(lambda:None,self.provider.write_authority,lambda *_:None,enabled=True)
        now=self.p.a.f.now;c=self.config
        snap=GoogleBusySnapshot(c.calendar_id,'professional','unit',now-timedelta(days=1),now+timedelta(days=2),
            now,(),hashlib.sha256(b'').hexdigest())
        raw=_json(asdict(snap));self.config_sha=_sha(_json(asdict(c)))
        eid=_sha(_json(['nexus-piloto',self.config_sha,now,now,raw]));self.evidence=(eid,now.isoformat(),now.isoformat(),raw)
        with self.provider('nexus-piloto','a'*64) as scope:self.template=scope._template(c,c.slots[0],eid)
        self.selected=now-timedelta(seconds=1)
        self.offer={'id':'A'*32,'clinic':'nexus-piloto','contact':'a'*64,'options':[['slot',c.slots[0].start.isoformat()]],
                    'calendar_bindings':{'slot':_encode(self.template)}}
        offer_raw=_json(self.offer)
        self.binding=replace(self.template,source_event_digest='b'*64,offer_sha256=_sha(offer_raw))
        self.source=('b'*64,offer_raw,'none','',None);self.cur=Cursor(self)
    def stage(self):
        with self.provider.write_authority(self.binding) as scope:
            return self.writer.prepare_in_transaction(self.cur,self.binding,scope)
    def claim(self,recovery=False):
        with self.owner('nexus-piloto','a'*64) as scope:scope.claim(self.cur,self.binding,recovery=recovery)
        old=self.journal;self.journal=(old[0],'unknown' if recovery else 'attempted',old[2]+1,None,None)
    def finalize(self,state):
        outcome=WriteOutcome(state,'synthetic',self.binding.intent.event_id,'etag' if state=='applied' else None)
        with self.owner('nexus-piloto','a'*64) as scope:scope.finalize(self.cur,self.binding,outcome)
        self.journal=(self.journal[0],state,self.journal[2],outcome.event_id,outcome.etag)
        return self.creates[self.binding.intent.booking_id]
    def test_concrete_prepare_same_cursor_lock_and_idempotent_journal(self):
        p=self.stage();self.assertEqual((p.state,p.persisted),('staged',False))
        r=self.creates[self.binding.intent.booking_id]
        self.assertEqual((r['state'],r['occupancy_version'],r['occupancy_state']),('confirmed',3,'held'))
        self.assertEqual(r['execution_id'],self.p.a.authority._digest.hex())
        self.assertEqual(self.stage().state,'staged');self.assertEqual(len(self.creates),1)
    def test_initial_claim_uses_nullable_defaults_without_terminal_insert_privileges(self):
        self.stage()
        statement=next(sql for sql,_ in self.cur.trace if sql.startswith('INSERT INTO trinity_test_booking_claim'))
        columns=statement.split('(',1)[1].split(')',1)[0].split(',')
        self.assertNotIn('event_id',columns)
        self.assertNotIn('occupancy_release_json',columns)
        record=self.creates[self.binding.intent.booking_id]
        self.assertIsNone(record['event_id'])
        self.assertIsNone(record['occupancy_release_json'])

    def test_unexpected_initial_default_rejects_before_journal(self):
        self.invalid_initial_default=True
        with self.assertRaises(SharedCreateRejected):self.stage()
        self.assertIsNone(self.journal)

    def test_offer_without_confirmation_is_readonly_not_prepare_authority(self):
        self.source=None
        with self.owner('nexus-piloto','a'*64) as scope:
            self.assertTrue(scope.check(self.cur,self.template));self.assertEqual(scope.appointments(self.cur,self.config,self.template),())
            with self.assertRaises(SharedCreateRejected):scope.prepare(self.cur,self.template)
        self.assertFalse(self.creates)
    def test_claim_unknown_recovery_never_reclaims_and_keeps_hold(self):
        self.stage();self.claim();r=self.finalize('unknown')
        self.assertEqual((r['state'],r['occupancy_state']),('unknown','held'))
        with self.assertRaises(SharedCreateRejected):self.claim()
        self.claim(recovery=True);self.assertEqual(self.finalize('applied')['occupancy_state'],'held')
        self.source=(*self.source[:2],'queued','confirmation',None)
        self.assertEqual(self.stage().state,'applied')
        with self.owner('nexus-piloto','a'*64) as scope:self.assertTrue(scope.check(self.cur,self.binding))
        with self.assertRaises(SharedCreateRejected):self.claim(recovery=True)
    def test_all_terminal_results_keep_blocking(self):
        for state in ('conflict','rejected'):
            with self.subTest(state=state):
                self.creates.clear();self.journal=None;self.stage();self.claim()
                self.assertEqual(self.finalize(state)['occupancy_state'],'held')
                with self.assertRaises(SharedCreateRejected):self.claim(recovery=True)
    def test_template_after_applied_includes_own_hold_without_claiming_it(self):
        self.stage();self.claim();self.finalize('applied')
        self.source=(*self.source[:2],'queued','confirmation',None)
        with self.owner('nexus-piloto','a'*64) as scope:
            self.assertTrue(scope.check(self.cur,self.template))
            holds=scope.appointments(self.cur,self.config,self.template)
            self.assertEqual(len(holds),1)
            self.assertLess(holds[0].start,self.template.intent.start)
        with self.provider('nexus-piloto','a'*64) as scope:
            self.assertFalse(scope.check(self.cur,self.template))

    def test_cas_failure_preserves_claim(self):
        self.stage();self.cas_failure=True
        with self.assertRaises(SharedCreateRejected):self.claim()
        self.assertEqual(self.creates[self.binding.intent.booking_id]['state'],'confirmed')
    def test_forged_binding_missing_selection_contact_and_revocation(self):
        good=self.binding
        for change in (dict(offer_sha256='f'*64),dict(source_event_digest='e'*64),dict(mapping_revision='wrong')):
            self.binding=replace(good,**change)
            with self.assertRaises(Exception):self.stage()
            self.assertFalse(self.creates)
        self.binding=good;self.revalidation=False
        with self.assertRaises(Exception):self.stage()
        self.revalidation=True;self.contact=(False,'PAI')
        with self.assertRaises(Exception):self.stage()
        self.contact=(True,'PAI');self.p.write[6]=True
        with self.assertRaises(Exception):self.stage()
        self.assertFalse(self.creates)
    def test_legacy_and_altered_evidence_fail_closed(self):
        self.stage();record=self.creates[self.binding.intent.booking_id]
        for key,bad in (('occupancy_version',2),('buffer_policy_digest','f'*64),('execution_id','foreign'),('occupancy_state','superseded')):
            value=record[key];record[key]=bad
            with self.subTest(key=key),self.assertRaises(Exception):self.claim()
            record[key]=value
    def test_foreign_contact_cannot_exclude_same_booking_hold(self):
        self.stage()
        with self.owner('nexus-piloto','c'*64) as scope:
            with self.assertRaises(SharedCreateRejected):scope.appointments(self.cur,self.config,self.binding)
    def test_foreign_calendar_buffered_hold_blocks_prepare_and_is_not_excluded(self):
        self.stage();r=self.creates.pop(self.binding.intent.booking_id);self.journal=None
        with self.owner('nexus-piloto','a'*64) as scope:
            ev=replace(scope._evidence(self.config,self.binding),booking='foreign',calendar='foreign-calendar',unit='foreign-unit')
        data=json.loads(r['confirmation_json'])
        data.update(booking_id='foreign',operation_id='foreign-op',idempotency_key='foreign-op',
                    calendar_id=ev.calendar,unit_id=ev.unit)
        r.update(booking_id='foreign',slot_key='foreign-op',confirmation_json=_json(data),
                 occupancy_digest=ev.occupancy_digest(),buffer_policy_digest=ev.buffer_digest())
        self.creates['foreign']=r
        with self.assertRaises(SharedCreateRejected):self.stage()
        self.assertEqual(set(self.creates),{'foreign'});self.assertIsNone(self.journal)
        with self.owner('nexus-piloto','a'*64) as scope:
            self.assertEqual(len(scope.appointments(self.cur,self.config,self.template)),1)

    def test_default_off_and_boolean_dependency_rejected(self):
        with self.assertRaises(ValueError):PilotSharedCreateAuthorityPG(configurations=self.p.configs)
        with self.assertRaises(ValueError):PilotSharedCreateAuthorityPG(configurations=lambda *_:True,enabled=True)
        with self.owner('nexus-piloto','a'*64) as scope:
            self.cur.connection.autocommit=True
            with self.assertRaises(SharedCreateRejected):scope.begin(self.cur)

if __name__=='__main__':unittest.main()
