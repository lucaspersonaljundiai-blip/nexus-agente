"""Composed offline ingest + real admission/projector, no PostgreSQL or provider.

Cancellation rows are explicitly seeded external-result fixtures, not executions.
The ingress fixture bypasses HTTP signature verification, never a signed-host E2E.
"""
from dataclasses import replace
from types import SimpleNamespace as NS
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import google_create_origin_release as origin
from nexus_adaptacao import google_shared_occupancy_projection as projection
from nexus_adaptacao.google_confirmed_create_owner_pg import ConfirmedCreate,_canonical as create_canonical
from nexus_adaptacao.family_calendar_write_pg import _encode,_decode,_canonical
from nexus_adaptacao.pilot_shared_create_authority_pg import _Scope,SharedCreateRejected
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3,fingerprint
from nexus_adaptacao.pilot_occupancy_projection_v3 import ProjectionV3Rejected
from test_booking_episode_runtime import EpisodeRuntimeTests,EpisodeCursor
from test_family_pilot_calendar_gate import CalendarGateTests
from test_family_pilot_offer_snapshot import KEY


def cancellation_result(binding):
    """Construct complete applied CREATE + first cancel evidence, offline only."""
    i=binding.intent
    ev=OccupancyV3(i.clinic_id,i.professional_id,i.calendar_id,i.unit_id,'service',
        i.booking_id,binding.mapping_revision,i.start,i.end,0,0)
    cmd=ConfirmedCreate(i,'operator',binding.contact_digest,'subject',ev.service,binding.slot_id,
        'UTC',binding.mapping_revision,binding.source_event_digest,i.operation_id)
    raw=create_canonical(cmd)
    cancel='cancel-'+hashlib.sha256(i.booking_id.encode()).hexdigest()
    fp=fingerprint('cancel',ev,None,'a'*64)
    ref=origin.CreateOriginClaimReferenceV1(i.clinic_id,i.booking_id,binding.source_event_digest,
        hashlib.sha256(raw.encode()).hexdigest(),'execution',1,1,i.calendar_id,i.professional_id,i.unit_id,
        'service',i.event_id,i.start,i.end,0,0,binding.mapping_revision,ev.buffer_digest(),ev.occupancy_digest(),occupancy_version=3)
    release=origin.CreateOriginReleaseV1(cancel,0,1,ev.occupancy_digest(),None,fp,i.event_id,None,'cancelled')
    claim=dict(booking_id=i.booking_id,schema_version=2,confirmation_json=raw,confirmation_ref=binding.source_event_digest,
        professional_id=i.professional_id,starts_at=i.start,ends_at=i.end,buffer_before_seconds=0,buffer_after_seconds=0,
        execution_id='execution',execution_fence=1,policy_version='fixture-policy',execution_expires_at=i.end,state='applied',
        event_id=i.event_id,slot_key=i.operation_id,occupancy_version=3,occupancy_revision=2,occupancy_state='cancelled',
        buffer_policy_revision=binding.mapping_revision,buffer_policy_digest=ev.buffer_digest(),occupancy_digest=ev.occupancy_digest(),
        occupancy_release_json=origin._canonical(release))
    book=dict(booking=i.booking_id,calendar=i.calendar_id,professional=i.professional_id,unit=i.unit_id,event=i.event_id,
        starts=i.start,ends=i.end,etag='"fixture-create"',active=False,pending=None,revision=1,occupancy_version=3,
        service_id='service',buffer_before_seconds=0,buffer_after_seconds=0,buffer_policy_revision=binding.mapping_revision,
        buffer_policy_digest=ev.buffer_digest(),occupancy_digest=ev.occupancy_digest(),origin_claim_reference=origin._canonical(ref))
    op=dict(operation_id=cancel,booking=i.booking_id,calendar=i.calendar_id,professional=i.professional_id,unit=i.unit_id,
        operation='cancel',state='applied',occupancy_version=3,source_booking_revision=0,source_occupancy_digest=ev.occupancy_digest(),
        occupancy_fingerprint=fp,confirmation_reference='cancel-confirmation',confirmation_digest='a'*64,
        source_starts=i.start,source_ends=i.end,source_service_id='service',source_buffer_before_seconds=0,
        source_buffer_after_seconds=0,source_buffer_policy_revision=binding.mapping_revision,source_buffer_policy_digest=ev.buffer_digest(),
        starts=i.start,ends=i.end,target_service_id=None,target_buffer_before_seconds=None,target_buffer_after_seconds=None,
        target_buffer_policy_revision=None,target_buffer_policy_digest=None,target_occupancy_digest=None)
    event=dict(operation_id=cancel,booking=i.booking_id,revision=1,event=i.event_id,resulting_etag=None,
        source_booking_revision=0,source_occupancy_digest=ev.occupancy_digest(),result_occupancy_digest=None,occupancy_fingerprint=fp)
    return claim,book,op,event


class ComposedCursor(EpisodeCursor):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.history=[];self.terminal={};self.connection=NS(autocommit=False)
    def execute(self,sql,args=()):
        norm=' '.join(sql.split())
        if norm=='SHOW transaction_isolation':self.result=[('read committed',)];return
        if 'pg_advisory_xact_lock' in norm:
            assert self._begun;self.result=[];return
        if norm.startswith('SELECT consent_confirmed,role'):
            self.result=[(True,'PAI')];return
        if norm.startswith('SELECT b.episode_id,b.confirmation_event_digest'):
            self.result=[]
            for item in self.history:
                b=item['binding'];terminal=self.terminal.get(b.intent.booking_id)
                self.result.append((b.episode_id or 'v1:'+b.source_event_digest,b.source_event_digest,_encode(b),
                    item['state'],b.intent.booking_id,
                    *(('applied',b.intent.professional_id,b.source_event_digest,'cancelled',False,None,1) if terminal else
                    ('confirmed',b.intent.professional_id,b.source_event_digest,'held',None,None,None))))
            return
        tables=(('FROM morpheus_changes_v1.applied_events',3,projection._EVENT),('FROM trinity_test_booking_claim',0,projection._CREATE),
                ('FROM morpheus_changes_v1.bookings',1,projection._BOOK),('FROM morpheus_changes_v1.operations',2,projection._OP))
        for marker,index,columns in tables:
            if marker in norm:
                self.result=[tuple(data[index][key] for key in columns) for data in self.terminal.values()];return
        if norm.startswith('SELECT b.confirmation_event_digest'):
            self.calls.append((sql,args));self.result=[]
            for item in self.history:
                b=item['binding']
                if (b.intent.clinic_id,b.slot_id,b.contact_digest,b.source_event_digest)==args:
                    e=self.event_rows.get((args[0],b.source_event_digest))
                    if e:self.result.append((b.source_event_digest,item['offer'],e[5],e[3],e[4]))
            return
        if norm.startswith('INSERT INTO nexus_family_pilot_bookings') and ',episode_id)' in sql:
            b=self.owner.admissions[-1]
            assert (args[9],args[7])==(b.episode_id,b.source_event_digest)
            assert all(x['binding'].source_event_digest!=b.source_event_digest for x in self.history)
            self.calls.append((sql,args));self.rowcount=1
            self.episodes.append((args[9],args[7],args[8]));self.bookings.add((args[0],args[9]))
            self.proofs[args[:2]]=(args[2],args[7],args[8])
            self.history.append(dict(binding=b,offer=args[8],state='staged'))
            return
        return super().execute(sql,args)
    def fetchmany(self,n):return self.result[:n]


class ComposedEpisodeTests(EpisodeRuntimeTests):
    def setUp(self):
        super().setUp();before=self.cur
        self.cur=ComposedCursor(self);self.cur.sessions=copy.deepcopy(before.sessions)
        self.config=NS(practitioner=NS(professional_id='professional'),service=NS(service_id='service',buffer_before_minutes=0,buffer_after_minutes=0))
        self.scope=_Scope(NS(_limit=100,_configs=NS(load_configuration=lambda cur,clinic:self.config)),self.clinic,self.contact)
        self.old_raw=self.raw('CONFIRMACAO V1 FIXTURE',identity='wamid.composed.old')
        event=pilot._digest(KEY,'family_pilot_event',self.clinic,'message','wamid.composed.old','')
        offer=_canonical(dict(clinic=self.clinic,contact=self.contact,options=[[self.template.slot_id,'Historical fixture']],
            calendar_bindings={self.template.slot_id:_encode(self.template)}))
        old=replace(self.template,source_event_digest=event,offer_sha256=hashlib.sha256(offer.encode()).hexdigest())
        self.cur.history.append(dict(binding=old,offer=offer,state='applied'))
        self.cur.journal[(self.clinic,old.intent.operation_id)]=(_encode(old),'applied',1,old.intent.event_id,'"fixture-create"')
        self.cur.terminal[old.intent.booking_id]=cancellation_result(old)
        self.cur.events[(self.clinic,event)]='historical reply'
        self.old_snapshot=copy.deepcopy((self.cur.history[0],self.cur.terminal[old.intent.booking_id]))
    def admit_episode(self,cur,binding):
        self.assertIs(cur,self.cur);self.assertTrue(cur._begun)
        with patch.object(self.scope,'_configuration',return_value=self.config):
            self.assertTrue(self.scope.admit_episode(cur,binding))
        self.admissions.append(binding);return True
    def require_released_predecessors(self,cur):
        with patch.object(self.scope,'begin',side_effect=lambda cur:self.begin(cur)):
            return self.scope.require_released_predecessors(cur)
    def confirm(self):
        offer=self.select()
        raw=self.raw(pilot._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply')
        result=self.ingest(raw)
        b=self.admissions[-1]
        self.assertEqual(_decode(self.cur.journal[(self.clinic,b.intent.operation_id)][0]),b)
        return raw,b,result
    def test_cancelled_v1_to_second_then_seeded_cancel_to_third_preserves_history(self):
        raw2,second,result=self.confirm()
        self.assertEqual(len(self.cur.history),2)
        # Explicit fixture boundary: no provider or cancellation worker executed.
        self.cur.history[-1]['state']='applied'
        self.cur.journal[(self.clinic,second.intent.operation_id)]=(_encode(second),'applied',1,second.intent.event_id,'"fixture-create"')
        self.cur.terminal[second.intent.booking_id]=cancellation_result(second)
        old_and_second=copy.deepcopy((self.cur.history,self.cur.terminal))
        self.ingest(self.raw('REINICIAR'))
        self.assertEqual(self.cur.sessions[self.key]['stage'],'motive')
        # Answer the normal questionnaire again before obtaining another offer.
        self.ingest(self.raw('1'));self.ingest(self.raw('1'))
        raw3,third,result=self.confirm()
        self.assertNotEqual(second.intent.booking_id,third.intent.booking_id)
        self.assertEqual(len(self.cur.history),3)
        self.assertEqual((self.cur.history[:2],self.cur.terminal),old_and_second)
        before=copy.deepcopy((self.cur.history,self.cur.journal,self.cur.episodes,self.cur.sessions))
        self.assertFalse(self.ingest(self.old_raw)['new'])
        self.assertFalse(self.ingest(raw2)['new'])
        self.assertFalse(self.ingest(raw3)['new'])
        self.assertEqual((self.cur.history,self.cur.journal,self.cur.episodes,self.cur.sessions),before)
        old=self.cur.history[0]['binding']
        self.assertEqual((self.cur.history[0],self.cur.terminal[old.intent.booking_id]),self.old_snapshot)
    def test_unknown_second_blocks_restart_and_cannot_escape_to_new_episode(self):
        self.confirm();self.cur.history[-1]['state']='unknown'
        before=copy.deepcopy((self.cur.history,self.cur.journal,self.cur.episodes,self.cur.sessions))
        with self.assertRaises(SharedCreateRejected):self.ingest(self.raw('REINICIAR'))
        self.assertEqual((self.cur.history,self.cur.journal,self.cur.episodes,self.cur.sessions),before)
    def test_late_journal_failure_rolls_back_new_episode_and_preserves_history(self):
        offer=self.select()
        before=copy.deepcopy((self.cur.history,self.cur.terminal,self.cur.journal,
                              self.cur.episodes,self.cur.sessions,self.cur.proofs,self.cur.events))
        self.cur.fail_journal=True
        with self.assertRaisesRegex(RuntimeError,'offline journal failure'):
            self.ingest(self.raw(pilot._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply'))
        self.assertEqual((self.cur.history,self.cur.terminal,self.cur.journal,
                         self.cur.episodes,self.cur.sessions,self.cur.proofs,self.cur.events),before)
        self.assertTrue(self.conn.rolled_back)

    def test_missing_cancellation_receipt_blocks_actual_confirm_before_insert(self):
        old=self.cur.history[0]['binding'];data=list(self.cur.terminal[old.intent.booking_id]);data[3]=dict(data[3],event='foreign')
        self.cur.terminal[old.intent.booking_id]=tuple(data)
        before=copy.deepcopy(self.cur.journal)
        offer=self.select()
        with self.assertRaises(ProjectionV3Rejected):self.ingest(self.raw(pilot._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply'))
        self.assertEqual(len(self.cur.history),1);self.assertEqual(self.cur.journal,before)

for cls in (CalendarGateTests,EpisodeRuntimeTests):
    for name in vars(cls):
        if name.startswith('test_'):setattr(ComposedEpisodeTests,name,None)

def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ComposedEpisodeTests)

if __name__=='__main__':unittest.main()
