"""Safety-mode offline tests. No actual message is dispatched."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.cascade_outbox import OutboxRetryPolicy
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.operational_safety import OperationalSafety
from nexus_adaptacao.scheduling_service import SchedulingService
from test_cascade import NOW, original


class UnknownDeliverySafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'agenda.sqlite'
        self.agenda = DurableAgenda.create(self.db,'one',original())
        self.engine = CascadeEngine(self.agenda,refresh=lambda _:None,
                                    hold_uncertain_delivery=True)
        self.engine.cancel('ba',now=NOW)
        auth=AccessStore(Path(tmp.name)/'users.sqlite')
        secret=auth.issue('one',role='clinic_admin',now=NOW).secret
        self.admin=auth.authenticate(secret,now=NOW)
        self.service=SchedulingService(self.db,lambda a,n:None,
                                       hold_uncertain_delivery=True)

    def reopen(self,clinic='one', strict=False, retry=None):
        return CascadeEngine(DurableAgenda.open(self.db,clinic),refresh=lambda _:None,
                             hold_uncertain_delivery=strict,retry_policy=retry)

    def test_expired_lease_is_quarantined_no_automatic_retry(self):
        lease=self.engine.claim_outbox(now=NOW,lease_seconds=10)[0]
        after=NOW+timedelta(seconds=11)
        self.assertEqual(self.reopen().claim_outbox(now=after),())
        self.assertEqual(self.reopen().outbox_status(now=after),{'review_required':1})
        self.assertEqual(self.reopen().claim_outbox(now=after+timedelta(seconds=1)),())
        with self.assertRaises(ValueError):
            self.reopen().acknowledge_handoff(lease.offer_id,lease.claim_token,now=after)

    def test_policy_sticky_after_restart_without_flag(self):
        self.assertEqual(self.service.execute(self.admin,'outbox_status',{},now=NOW)['counts'],{'queued':1})
        with self.reopen().agenda.lock:
            self.assertTrue(self.reopen_flag_from_db())
        lease=self.reopen().claim_outbox(now=NOW,lease_seconds=8)[0]
        self.assertEqual(self.reopen().claim_outbox(now=NOW+timedelta(seconds=9)),())
        self.assertEqual(self.reopen().outbox_status(now=NOW+timedelta(seconds=9)),{'review_required':1})

    def reopen_flag_from_db(self):
        with sqlite3.connect(self.db) as db:
            return db.execute('SELECT hold_uncertain FROM cascade_delivery_policy WHERE clinic_id=?',('one',)).fetchone()==(1,)

    def test_ambiguous_explicit_release_is_held(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.assertEqual(self.engine.release_handoff(lease.offer_id,lease.claim_token,now=NOW)['status'],'review_required')
        self.assertEqual(self.engine.claim_outbox(now=NOW+timedelta(seconds=1)),())
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT cause FROM cascade_delivery_uncertainties WHERE clinic_id=?',('one',)).fetchone(),('ambiguous_release',))

    def test_invalid_offer_already_leased_is_held_not_silently_obsolete(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        with self.agenda.lock:
            patient=self.agenda.patients[lease.patient_token]
            self.agenda.patients[lease.patient_token]=replace(patient,contact_authorized=False)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'review_required':1})
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT cause FROM cascade_delivery_uncertainties WHERE clinic_id=?',('one',)).fetchone(),('offer_changed',))

    def test_expired_offer_lease_is_held(self):
        self.engine.claim_outbox(now=NOW)[0]
        self.assertEqual(self.engine.outbox_status(now=NOW+timedelta(minutes=21))['review_required'],1)

    def test_retry_policy_does_not_override_strict_mode(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        pol=OutboxRetryPolicy(max_attempts=4)
        strict=self.reopen(retry=pol)
        self.assertEqual(strict.release_handoff(lease.offer_id,lease.claim_token,now=NOW)['status'],'review_required')
        self.assertEqual(strict.claim_outbox(now=NOW+timedelta(minutes=2)),())

    def test_active_lease_can_ack_normally(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        result=self.engine.acknowledge_handoff(lease.offer_id,lease.claim_token,now=NOW)
        self.assertEqual(result['status'],'local_handoff_recorded')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'handed_off':1})
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cascade_delivery_uncertainties').fetchone()[0],0)

    def test_queued_unclaimed_invalid_offer_stays_obsolete(self):
        with self.agenda.lock:
            self.agenda.patients['b']=replace(self.agenda.patients['b'],contact_authorized=False)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1})
        self.assertEqual(self.engine.claim_outbox(now=NOW),())

    def test_admin_can_review_without_patient_identifiers(self):
        self.engine.claim_outbox(now=NOW,lease_seconds=3)
        self.engine.outbox_status(now=NOW+timedelta(seconds=4))
        result=self.service.execute(self.admin,'safety_held_handoffs',{},now=NOW)
        self.assertEqual(result['count'],1)
        self.assertNotIn('patient_token',json.dumps(result))
        self.assertNotIn('contact_authorized',json.dumps(result))

    def test_manual_discard_keeps_unknown_delivery_and_cannot_resend(self):
        claim=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(claim.offer_id,claim.claim_token,now=NOW)
        payload={'offer_id':claim.offer_id,'review_acknowledged':True}
        a=self.service.execute(self.admin,'safety_discard_handoff',payload,now=NOW)
        b=self.service.execute(self.admin,'safety_discard_handoff',payload,now=NOW)
        self.assertEqual(a,b)
        self.assertEqual(a['was_sent_externally'],'unknown')
        self.assertEqual(self.engine.claim_outbox(now=NOW),())
        self.assertEqual(self.engine.outbox_status(now=NOW),{'discarded_after_pause':1})

    def test_safety_status_surfaces_review_count_without_private_information(self):
        before=OperationalSafety(self.db,'one').status()
        self.assertEqual(before['held_handoff_count'],0)
        self.assertFalse(before['admin_attention_required'])
        claim=self.engine.claim_outbox(now=NOW,lease_seconds=2)[0]
        self.engine.outbox_status(now=NOW+timedelta(seconds=3))
        status=self.service.execute(self.admin,'safety_status',{},now=NOW)
        self.assertEqual(status['held_handoff_count'],1)
        self.assertTrue(status['admin_attention_required'])
        self.assertNotIn('patient_token',json.dumps(status))
        self.service.execute(self.admin,'safety_discard_handoff',{
            'offer_id':claim.offer_id,'review_acknowledged':True},now=NOW)
        after=self.service.execute(self.admin,'safety_status',{},now=NOW)
        self.assertEqual(after['held_handoff_count'],0)
        self.assertFalse(after['admin_attention_required'])

    def test_other_clinic_review_not_reported(self):
        DurableAgenda.create(self.db,'two',original())
        self.engine.claim_outbox(now=NOW,lease_seconds=2)
        self.engine.outbox_status(now=NOW+timedelta(seconds=3))
        self.assertEqual(OperationalSafety(self.db,'two').status()['held_handoff_count'],0)
        self.assertFalse(OperationalSafety(self.db,'two').status()['admin_attention_required'])

    def test_paused_status_remains_attention_required_without_outbox(self):
        OperationalSafety(self.db,'one').pause(reason='manual_pause',now=NOW)
        status=OperationalSafety(self.db,'one').status()
        self.assertEqual(status['state'],'paused')
        self.assertTrue(status['admin_attention_required'])

    def test_multi_clinic_policy_isolation(self):
        DurableAgenda.create(self.db,'two',original())
        second=self.reopen('two')
        second.cancel('ba',now=NOW)
        lease1=self.engine.claim_outbox(now=NOW,lease_seconds=10)[0]
        lease2=second.claim_outbox(now=NOW,lease_seconds=10)[0]
        now=NOW+timedelta(seconds=11)
        self.assertEqual(self.engine.claim_outbox(now=now),())
        self.assertEqual(self.engine.outbox_status(now=now),{'review_required':1})
        new=second.claim_outbox(now=now)
        self.assertEqual(len(new),1)
        self.assertNotEqual(new[0].claim_token,lease2.claim_token)
        self.assertEqual(new[0].offer_id,lease1.offer_id)

    def test_concurrent_expiry_records_only_one_uncertainty(self):
        self.engine.claim_outbox(now=NOW,lease_seconds=5)
        later=NOW+timedelta(seconds=6)
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses=list(pool.map(lambda _: self.reopen().outbox_status(now=later),range(6)))
        self.assertEqual(statuses,[{'review_required':1}]*6)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cascade_delivery_uncertainties WHERE clinic_id=?',('one',)).fetchone()[0],1)

    def test_rollback_atomic_when_audit_write_fails(self):
        self.engine.claim_outbox(now=NOW,lease_seconds=5)
        later=NOW+timedelta(seconds=6)
        import nexus_adaptacao.cascade_outbox as target
        actual=target.CascadeOutbox._hold_uncertain
        def broken(self,*args,**kwargs):
            actual(self,*args,**kwargs)
            raise RuntimeError('simulated local failure')
        with patch.object(target.CascadeOutbox,'_hold_uncertain',broken):
            with self.assertRaises(RuntimeError):
                self.engine.outbox_status(now=later)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT status FROM cascade_outbox WHERE clinic_id=?',('one',)).fetchone()[0],'leased')
            self.assertEqual(db.execute('SELECT count(*) FROM cascade_delivery_uncertainties').fetchone()[0],0)

    def test_invalid_configuration_rejected(self):
        for invalid in ('yes',1,None,[],{}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(TypeError):
                    self.reopen(strict=invalid)
                with self.assertRaises(TypeError):
                    SchedulingService(self.db,lambda a,n:None,hold_uncertain_delivery=invalid)

    def test_diagnostics_no_messages_and_no_calendar_writes(self):
        self.engine.claim_outbox(now=NOW,lease_seconds=2)
        result=self.service.execute(self.admin,'outbox_status',{},now=NOW+timedelta(seconds=3))
        self.assertEqual(result['counts'],{'review_required':1})
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(result['google_written'],False)
        self.assertEqual(OperationalSafety(self.db,'one').status()['state'],'running')


if __name__=='__main__':
    unittest.main()
