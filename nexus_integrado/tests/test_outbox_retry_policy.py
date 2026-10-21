"""Extra reliability contract: simulated queue, never external messages."""
from datetime import timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.cascade_outbox import OutboxRetryPolicy
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.access import AccessStore
from test_cascade import NOW, original


def engine_at(db, clinic='clinica', policy=None):
    return CascadeEngine(DurableAgenda.open(db, clinic), refresh=lambda _: None,
                         retry_policy=policy)


class OutboxBoundedRetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'nexus.sqlite'
        self.policy = OutboxRetryPolicy(max_attempts=3, base_delay_seconds=15, max_delay_seconds=25)
        agenda = DurableAgenda.create(self.db, 'clinica', original())
        self.engine = CascadeEngine(agenda, refresh=lambda _: None, retry_policy=self.policy)
        self.offer = self.engine.cancel('ba', now=NOW).newly_prepared[0]

    def test_first_failure_is_backed_off_not_immediately_released_to_sender(self):
        claim = self.engine.claim_outbox(now=NOW)[0]
        failed = self.engine.release_handoff(claim.offer_id, claim.claim_token, now=NOW)
        self.assertEqual(failed['status'], 'retry_scheduled')
        self.assertEqual(self.engine.outbox_status(now=NOW), {'queued':1})
        self.assertEqual(engine_at(self.db, policy=self.policy).claim_outbox(now=NOW), ())
        self.assertEqual(engine_at(self.db, policy=self.policy).claim_outbox(now=NOW+timedelta(seconds=14)), ())
        ready = engine_at(self.db, policy=self.policy).claim_outbox(now=NOW+timedelta(seconds=15))
        self.assertEqual(len(ready),1)
        self.assertEqual(ready[0].attempts,2)

    def test_lost_lease_goes_through_backoff(self):
        claim = self.engine.claim_outbox(now=NOW,lease_seconds=10)[0]
        later=NOW+timedelta(seconds=11)
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(now=later),())
        with self.assertRaises(ValueError):
            engine_at(self.db,policy=self.policy).acknowledge_handoff(claim.offer_id,claim.claim_token,now=later)
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(now=later+timedelta(seconds=14)),())
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(now=later+timedelta(seconds=15))[0].attempts,2)

    def test_repeated_failures_reach_quarantine_and_do_not_send_more(self):
        moments = [NOW, NOW+timedelta(seconds=15), NOW+timedelta(seconds=40)]
        for idx, moment in enumerate(moments):
            claim=engine_at(self.db, policy=self.policy).claim_outbox(now=moment)[0]
            response=engine_at(self.db, policy=self.policy).release_handoff(
                claim.offer_id,claim.claim_token,now=moment)
            self.assertEqual(response['status'], 'dead_letter' if idx==2 else 'retry_scheduled')
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(now=NOW+timedelta(minutes=5)),())
        self.assertEqual(engine_at(self.db,policy=self.policy).outbox_status(now=NOW),{'dead_letter':1})
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT attempts FROM cascade_outbox WHERE clinic_id=?',('clinica',)).fetchone()[0],3)

    def test_ack_from_valid_lease_does_not_schedule_retry(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        result=engine_at(self.db,policy=self.policy).acknowledge_handoff(lease.offer_id,lease.claim_token,now=NOW)
        self.assertEqual(result['status'],'local_handoff_recorded')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'handed_off':1})

    def test_expired_offer_invalidates_backoff(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(lease.offer_id, lease.claim_token, now=NOW)
        later=NOW+timedelta(minutes=21)
        ids=[x.offer_id for x in engine_at(self.db,policy=self.policy).claim_outbox(now=later)]
        self.assertNotIn(lease.offer_id,ids)
        self.assertEqual(engine_at(self.db,policy=self.policy).outbox_status(now=later).get('obsolete'),1)

    def test_utc_and_local_offset_use_same_retry_instant(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(lease.offer_id,lease.claim_token,now=NOW)
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(
            now=(NOW+timedelta(seconds=14)).astimezone(timezone.utc)),())
        ready=engine_at(self.db,policy=self.policy).claim_outbox(
            now=(NOW+timedelta(seconds=15)).astimezone(timezone.utc))
        self.assertEqual(len(ready),1)

    def test_persists_next_attempt_and_recovers_across_instances(self):
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(lease.offer_id,lease.claim_token,now=NOW)
        with sqlite3.connect(self.db) as db:
            recorded=db.execute('SELECT next_attempt_at FROM cascade_outbox WHERE clinic_id=?',('clinica',)).fetchone()[0]
        self.assertEqual(recorded,(NOW+timedelta(seconds=15)).astimezone(timezone.utc).isoformat())
        self.assertEqual(engine_at(self.db,policy=self.policy).claim_outbox(now=NOW+timedelta(seconds=1)),())

    def test_other_clinic_retry_does_not_affect_first_clinic(self):
        DurableAgenda.create(self.db,'outra',original())
        second=engine_at(self.db,'outra',self.policy)
        second.cancel('ba',now=NOW)
        claim=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(claim.offer_id,claim.claim_token,now=NOW)
        self.assertEqual(len(second.claim_outbox(now=NOW)),1)
        self.assertEqual(self.engine.claim_outbox(now=NOW),())

    def test_schema_upgrade_from_773_version_does_not_drop_pending_offer(self):
        with sqlite3.connect(self.db) as db:
            db.execute('ALTER TABLE cascade_outbox DROP COLUMN next_attempt_at')
        refreshed=engine_at(self.db,policy=self.policy)
        self.assertEqual(len(refreshed.claim_outbox(now=NOW)),1)
        with sqlite3.connect(self.db) as db:
            self.assertIn('next_attempt_at',{row[1] for row in db.execute('PRAGMA table_info(cascade_outbox)')})

    def test_invalid_policy_values_fail_closed(self):
        for cfg in ({'max_attempts':0},{'max_attempts':21},{'max_attempts':True},
                    {'base_delay_seconds':0},{'max_delay_seconds':5},
                    {'max_delay_seconds':3601}):
            with self.subTest(cfg=cfg),self.assertRaises(ValueError):
                OutboxRetryPolicy(**cfg)

    def test_service_accepts_retry_policy_but_never_transmits(self):
        access=AccessStore(self.db.parent/'access.sqlite')
        identity=access.authenticate(access.issue('clinica',role='operator',now=NOW).secret,now=NOW)
        service=SchedulingService(self.db,lambda agenda,now:None,retry_policy=self.policy)
        claimed=service.execute(identity,'outbox_claim',{},now=NOW)['handoffs'][0]
        released=service.execute(identity,'outbox_release',{
            'offer_id':claimed['offer_id'],'claim_token':claimed['claim_token']},now=NOW)
        self.assertEqual(released['status'],'retry_scheduled')
        result=service.execute(identity,'outbox_claim',{},now=NOW)
        self.assertEqual(result['handoffs'],[])
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)

if __name__=='__main__': unittest.main()
