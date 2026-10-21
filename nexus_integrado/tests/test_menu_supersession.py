"""Offline simulation of superseding signed NEXUS polls.

Tests verify durable "latest menu only" checks, but do NOT assert delivery,
real provider authentication, single use across services or real bookings.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context

NOW = datetime(2026, 10, 21, 14, tzinfo=timezone.utc)
HMAC = b"fictional-menu-key-only-32-bytes-long-zzz"
DIGEST = b"fictional-digest-key-only-32-bytes-long"
CLINIC = "mockclinic1"
CONTACT = "not_a_real_person"


def menu(kind=0):
    return plan_interactive_menu("Qual dia prefere?", (
        MenuChoice("day:1", "Segunda"),
        MenuChoice("day:2", "Terça"),
        MenuChoice("day:3", "Quarta")), page=0)


def make_token(*, for_clinic=CLINIC, for_contact=CONTACT, at=NOW, form=None):
    return seal_menu_context(
        form if form is not None else menu(),
        clinic_id=for_clinic, contact_reference=for_contact,
        issued_at=at, secret=HMAC)


class LatestMenuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/"menus.sqlite3"
        self.ledger = DemoMenuReplyLedger(self.path, digest_key=DIGEST)

    def tearDown(self):
        self.temp.cleanup()

    def activate(self, token, *, clinic=CLINIC, contact=CONTACT, at=NOW, form=None):
        return self.ledger.activate_demo_menu(
            token=token, menu=form if form is not None else menu(),
            clinic_id=clinic, contact_reference=contact,
            now=at+timedelta(seconds=1), signing_secret=HMAC)

    def receive(self, token, reply_id="day:1", *, clinic=CLINIC,
                contact=CONTACT, at=NOW, form=None):
        return self.ledger.receive_active_demo_reply(
            token=token, menu=form if form is not None else menu(),
            reply_id=reply_id, clinic_id=clinic,
            contact_reference=contact, now=at+timedelta(seconds=2),
            signing_secret=HMAC)

    def test_requires_activation_before_any_reply(self):
        with self.assertRaises(PermissionError):
            self.receive(make_token())
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 0)

    def test_activated_menu_accepts_one_reply_without_booking(self):
        tok=make_token()
        self.assertTrue(self.activate(tok)["activated"])
        result=self.receive(tok)
        self.assertTrue(result["first_reply_registered"])
        self.assertTrue(result["active_menu_checked_atomically"])
        self.assertTrue(result["requires_second_click"])
        self.assertEqual(result["appointments_booked"], 0)
        self.assertEqual(result["billable_patients"], 0)
        self.assertEqual(result["provider_messages_sent"], 0)

    def test_repeated_activation_is_idempotent(self):
        tok=make_token()
        self.activate(tok)
        again=self.activate(tok)
        self.assertTrue(again["already_active"])
        self.assertFalse(again["activated"])

    def test_new_menu_deactivates_old_menu(self):
        older=make_token()
        newer=make_token(at=NOW+timedelta(microseconds=1))
        self.activate(older)
        self.assertTrue(self.activate(newer)["supersedes_previous"])
        with self.assertRaises(PermissionError):
            self.receive(older)
        self.assertTrue(self.receive(newer)["first_reply_registered"])

    def test_old_token_cannot_be_reactivated(self):
        older=make_token()
        newer=make_token(at=NOW+timedelta(microseconds=1))
        self.activate(older)
        self.activate(newer)
        with self.assertRaises(PermissionError):
            self.activate(older)

    def test_old_token_reactivation_denied_after_restart(self):
        older=make_token()
        newer=make_token(at=NOW+timedelta(microseconds=1))
        self.activate(older)
        self.activate(newer)
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=DIGEST)
        with self.assertRaises(PermissionError):
            self.activate(older)

    def test_old_token_duplicate_reply_denied_after_replacement(self):
        older=make_token()
        newer=make_token(at=NOW+timedelta(microseconds=1))
        self.activate(older)
        self.receive(older)
        self.activate(newer)
        with self.assertRaises(PermissionError):
            self.receive(older)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)

    def test_same_active_reply_duplicate_is_idempotent(self):
        tok=make_token()
        self.activate(tok)
        self.receive(tok)
        self.assertTrue(self.receive(tok)["identical_replay_detected"])
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)

    def test_same_active_reply_different_choice_denied(self):
        tok=make_token()
        self.activate(tok)
        self.receive(tok)
        with self.assertRaises(PermissionError):
            self.receive(tok,"day:2")

    def test_separate_contacts_have_separate_latest_menus(self):
        first=make_token(for_contact="alice_fiction")
        second=make_token(for_contact="bob_fiction")
        self.activate(first,contact="alice_fiction")
        self.activate(second,contact="bob_fiction")
        self.receive(first,contact="alice_fiction")
        self.receive(second,contact="bob_fiction")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),2)

    def test_separate_clinics_are_isolated(self):
        first=make_token()
        second=make_token(for_clinic="mockclinic2")
        self.activate(first)
        self.activate(second,clinic="mockclinic2")
        self.receive(second,clinic="mockclinic2")
        self.receive(first)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)
        self.assertEqual(self.ledger.count(clinic_id="mockclinic2"),1)

    def test_cross_contact_forgery_rejected_without_activation(self):
        tok=make_token()
        with self.assertRaises(PermissionError):
            self.activate(tok,contact="an_unrelated_contact")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_older_unseen_token_cannot_override_newer(self):
        earlier=make_token(at=NOW)
        later=make_token(at=NOW+timedelta(seconds=2))
        self.activate(later,at=NOW+timedelta(seconds=2))
        with self.assertRaises(ValueError):
            self.activate(earlier,at=NOW+timedelta(seconds=3))

    def test_equal_timestamp_distinct_menus_cannot_supersede(self):
        first=make_token()
        second=make_token()
        self.assertNotEqual(first,second)
        self.activate(first)
        with self.assertRaises(ValueError):
            self.activate(second)
        self.assertTrue(self.receive(first)["first_reply_registered"])
        with self.assertRaises(PermissionError):
            self.receive(second)

    def test_navigation_remains_non_booking(self):
        opts=plan_interactive_menu("Qual horário?",tuple(
            MenuChoice(f"pick:{i}",f"Dia {i}") for i in range(16)),page=0)
        token=make_token(form=opts)
        self.activate(token,form=opts)
        answer=self.receive(token,reply_id=opts["navigation_ids"]["next"],form=opts)
        self.assertEqual(answer["action"],"refresh_menu")
        self.assertEqual(answer["appointments_booked"],0)
        self.assertFalse(answer["requires_second_click"])

    def test_unoffered_reply_denied(self):
        tok=make_token()
        self.activate(tok)
        with self.assertRaises(ValueError):
            self.receive(tok,reply_id="day:99")

    def test_no_raw_tokens_or_contact_stored(self):
        tok=make_token()
        self.activate(tok)
        self.receive(tok)
        raw=self.path.read_bytes()
        self.assertNotIn(tok.encode(),raw)
        self.assertNotIn(CONTACT.encode(),raw)
        self.assertNotIn(b"day:1",raw)

    def test_concurrent_identical_responses_only_one_accepted(self):
        tok=make_token()
        self.activate(tok)
        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes=list(pool.map(lambda i:self.receive(tok),range(8)))
        self.assertEqual(sum(o["first_reply_registered"] for o in outcomes),1)
        self.assertEqual(sum(o["identical_replay_detected"] for o in outcomes),7)

    def test_an_already_replied_legacy_token_cannot_be_activated(self):
        tok=make_token()
        self.ledger.receive_demo_reply(token=tok,menu=menu(),reply_id="day:1",
            clinic_id=CLINIC,contact_reference=CONTACT,now=NOW+timedelta(seconds=2),
            signing_secret=HMAC)
        with self.assertRaises(PermissionError):
            self.activate(tok)

    def test_expired_menu_cannot_be_activated(self):
        tok=make_token()
        with self.assertRaises(ValueError):
            self.activate(tok,at=NOW+timedelta(minutes=6))

    def test_no_contact_pii_in_ledger_even_after_supersession(self):
        a=make_token(for_contact="PRIVATE-CONTACT-ORIGINAL")
        b=make_token(for_contact="PRIVATE-CONTACT-ORIGINAL",at=NOW+timedelta(microseconds=1))
        self.activate(a,contact="PRIVATE-CONTACT-ORIGINAL")
        self.activate(b,contact="PRIVATE-CONTACT-ORIGINAL")
        self.receive(b,contact="PRIVATE-CONTACT-ORIGINAL")
        self.assertNotIn(b"PRIVATE-CONTACT-ORIGINAL",self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
