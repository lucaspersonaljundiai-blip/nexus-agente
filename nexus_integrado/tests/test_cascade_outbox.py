"""No real patient details, calendar write or transport in these tests."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.workflow import ClientPreference
from test_cascade import NOW, original, open_engine


def process_claim(path):
    claims = open_engine(path).claim_outbox(now=NOW, max_items=1)
    return [x.offer_id for x in claims]


class CascadeOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/'nexus.sqlite'
        self.engine=CascadeEngine(DurableAgenda.create(self.db,'clinica',original()),refresh=lambda now:None)

    def test_newly_prepared_has_durable_queued_handoff(self):
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        self.assertEqual(self.engine.outbox_status(now=NOW), {'queued':1})
        claims=open_engine(self.db).claim_outbox(now=NOW)
        self.assertEqual(len(claims),1)
        self.assertEqual(claims[0].offer_id,offer.offer_id)
        self.assertEqual(claims[0].option_ids,offer.option_ids)
        self.assertEqual(claims[0].attempts,1)
        self.assertEqual(open_engine(self.db).claim_outbox(now=NOW),())
        self.assertEqual(open_engine(self.db).outbox_status(now=NOW),{'leased':1})

    def test_lease_recovery_and_old_token_rejected(self):
        self.engine.cancel('ba',now=NOW)
        first=self.engine.claim_outbox(now=NOW,lease_seconds=20)[0]
        later=NOW+timedelta(seconds=21)
        second=open_engine(self.db).claim_outbox(now=later)[0]
        self.assertNotEqual(first.claim_token,second.claim_token)
        self.assertEqual(second.attempts,2)
        with self.assertRaises(ValueError):
            self.engine.acknowledge_handoff(first.offer_id,first.claim_token,now=later)
        good=self.engine.acknowledge_handoff(second.offer_id,second.claim_token,now=later)
        self.assertEqual(good['status'],'local_handoff_recorded')
        self.assertEqual(good['messages_sent'],0)
        again=self.engine.acknowledge_handoff(second.offer_id,second.claim_token,now=later)
        self.assertEqual(again['status'],'already_handed_off')
        self.assertEqual(open_engine(self.db).claim_outbox(now=later),())

    def test_release_allows_retry_without_duplication(self):
        self.engine.cancel('ba',now=NOW)
        claimed=self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(claimed.offer_id,claimed.claim_token,now=NOW)
        claimed2=open_engine(self.db).claim_outbox(now=NOW)[0]
        self.assertEqual(claimed2.attempts,2)
        self.assertNotEqual(claimed.claim_token,claimed2.claim_token)
        with self.assertRaises(ValueError):
            self.engine.release_handoff(claimed.offer_id,claimed.claim_token,now=NOW)

    def test_expired_unconfirmed_offer_is_not_redelivered(self):
        old=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        result=open_engine(self.db).tick(now=NOW+timedelta(minutes=21))
        self.assertEqual(result.newly_prepared[0].patient_token,'c')
        counts=self.engine.outbox_status(now=NOW+timedelta(minutes=21))
        self.assertEqual(counts,{'obsolete':1,'queued':1})
        offers=open_engine(self.db).claim_outbox(now=NOW+timedelta(minutes=21))
        self.assertEqual(len(offers),1)
        self.assertNotEqual(offers[0].offer_id,old.offer_id)

    def test_declined_offer_is_obsoleted_while_next_offer_is_queued(self):
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        result=self.engine.respond(first.offer_id,None,now=NOW)
        self.assertEqual(result.decision['status'],'declined')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1,'queued':1})

    def test_consent_revoked_no_offer_or_handoff_for_that_patient(self):
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        with self.engine.agenda.lock:
            profile=self.engine.agenda.patients['b']
            self.engine.agenda.patients['b']=replace(profile,contact_authorized=False)
        updated=open_engine(self.db).tick(now=NOW)
        self.assertEqual(updated.newly_prepared[0].patient_token,'c')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1,'queued':1})
        claimed=self.engine.claim_outbox(now=NOW)
        self.assertEqual([item.patient_token for item in claimed],['c'])
        self.assertEqual(self.engine.agenda.offers[first.offer_id].status,'stale')

    def test_changed_slot_invalidates_unsent_poll(self):
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        with self.engine.agenda.lock:
            slot=self.engine.agenda.slots['d1']
            self.engine.agenda.slots['d1']=replace(slot,source_version='changed')
        updated=self.engine.tick(now=NOW)
        self.assertEqual(updated.newly_prepared[0].patient_token,'c')
        self.assertEqual(self.engine.agenda.offers[first.offer_id].status,'stale')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1,'queued':1})

    def test_rollback_reverts_outbox_with_booking_change(self):
        with self.assertRaises(RuntimeError):
            with self.engine.agenda.lock:
                self.engine.cancel('ba',now=NOW)
                raise RuntimeError('transaction interrupted')
        self.assertEqual(self.engine.outbox_status(now=NOW),{})
        self.assertEqual(DurableAgenda.open(self.db,'clinica').bookings['ba'].status,'confirmed')

    def test_two_worker_processes_cannot_claim_same_offer(self):
        self.engine.cancel('ba',now=NOW)
        with ProcessPoolExecutor(max_workers=2) as pool:
            results=[f.result(timeout=20) for f in [pool.submit(process_claim,str(self.db)) for _ in range(2)]]
        self.assertEqual(sum(len(result) for result in results),1)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})

    def test_clinic_separation_even_if_offer_ids_overlap(self):
        DurableAgenda.create(self.db,'outra',original())
        other=open_engine(self.db,'outra')
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        second=other.cancel('ba',now=NOW).newly_prepared[0]
        self.assertEqual(first.offer_id,second.offer_id)
        self.assertEqual(len(self.engine.claim_outbox(now=NOW)),1)
        self.assertEqual(len(other.claim_outbox(now=NOW)),1)

    def test_existing_interactive_poll_is_not_queued_for_duplicate_message(self):
        # The customer is already using the on-screen click poll.
        with self.engine.agenda.lock:
            self.engine.agenda.confirm_cancel('ba',now=NOW)
            manual=self.engine.agenda.create_offer('b',now=NOW,require_slot_id='d1')
            self.engine._enqueue('d1','manual-backfill',now=NOW,depth=0)
        result=self.engine.tick(now=NOW)
        self.assertEqual(result.newly_prepared[0].offer_id,manual.offer_id)
        self.assertEqual(self.engine.outbox_status(now=NOW),{})
        self.assertEqual(self.engine.claim_outbox(now=NOW),())

    def test_upgrade_backfills_prepared_cascade_offers_not_manual_polls(self):
        original_offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        # Simulate a 752-test version without this new outbox table.
        with self.engine.agenda.lock:
            self.engine.agenda.lock.db.execute('DELETE FROM cascade_outbox')
        migrated=open_engine(self.db)
        self.assertEqual(migrated.outbox_status(now=NOW),{'queued':1})
        self.assertEqual(migrated.claim_outbox(now=NOW)[0].offer_id,original_offer.offer_id)
        self.assertEqual(open_engine(self.db).outbox_status(now=NOW),{'leased':1})

    def test_max_claim_and_lease_are_restricted(self):
        self.engine.cancel('ba',now=NOW)
        for args in ({'max_items':0},{'max_items':51},{'lease_seconds':0},
                     {'lease_seconds':601},{'max_items':True},{'lease_seconds':True}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                self.engine.claim_outbox(now=NOW,**args)

    def test_outbox_survives_sqlite_backup(self):
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        backup=self.engine.agenda.backup(Path(self.temp.name)/'backup.sqlite')
        restored=open_engine(backup)
        self.assertEqual(restored.claim_outbox(now=NOW)[0].offer_id,offer.offer_id)
        self.assertEqual(restored.outbox_status(now=NOW),{'leased':1})


if __name__=='__main__':unittest.main()
