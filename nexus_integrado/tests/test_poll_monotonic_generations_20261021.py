"""Chronological ordering of synthetic patient preference polls.

The same timestamp does NOT establish which of two different menus is newer.
Offline SQLite only: zero transport, patient records, bookings or charges.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context

NOW = datetime(2026, 10, 21, 16, 0, tzinfo=timezone.utc)
KEY = b"offline-poll-chronology-hmac-key-0123456789"
STORE_KEY = b"separate-offline-poll-digest-key-01234567"


def menu():
    return plan_interactive_menu("Dia preferido?", (
        MenuChoice("day:1", "Primeira opção"),
        MenuChoice("day:2", "Segunda opção"),
    ))


class PollChronologyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "polls.sqlite"
        self.ledger = DemoMenuReplyLedger(self.path, digest_key=STORE_KEY)

    def token(self, when=NOW, clinic="demo-a", contact="synthetic-contact"):
        return seal_menu_context(
            menu(), clinic_id=clinic, contact_reference=contact,
            issued_at=when, secret=KEY)

    def activate(self, tok, clinic="demo-a", contact="synthetic-contact"):
        return self.ledger.activate_demo_menu(
            token=tok, menu=menu(), clinic_id=clinic,
            contact_reference=contact, now=NOW + timedelta(seconds=4),
            signing_secret=KEY)

    def reply(self, tok, clinic="demo-a", contact="synthetic-contact"):
        return self.ledger.receive_active_demo_reply(
            token=tok, menu=menu(), reply_id="day:1",
            clinic_id=clinic, contact_reference=contact,
            now=NOW + timedelta(seconds=5), signing_secret=KEY)

    def test_01_first_generation_activates(self):
        self.assertTrue(self.activate(self.token())["activated"])

    def test_02_same_token_reactivation_is_idempotent(self):
        tok = self.token()
        self.activate(tok)
        self.assertTrue(self.activate(tok)["already_active"])

    def test_03_equal_timestamp_distinct_generations_are_ambiguous(self):
        first, other = self.token(), self.token()
        self.activate(first)
        with self.assertRaises(ValueError):
            self.activate(other)
        self.assertTrue(self.reply(first)["first_reply_registered"])

    def test_04_tie_denial_persists_after_database_restart(self):
        first, other = self.token(), self.token()
        self.activate(first)
        self.ledger = DemoMenuReplyLedger(self.path, digest_key=STORE_KEY)
        with self.assertRaises(ValueError):
            self.activate(other)
        self.assertEqual(self.ledger.count(clinic_id="demo-a"), 0)

    def test_05_genuinely_newer_generation_supersedes(self):
        first = self.token()
        later = self.token(NOW + timedelta(microseconds=1))
        self.activate(first)
        self.assertTrue(self.activate(later)["supersedes_previous"])
        with self.assertRaises(PermissionError):
            self.reply(first)
        self.assertTrue(self.reply(later)["first_reply_registered"])

    def test_06_older_unseen_token_cannot_replace_latest(self):
        earlier = self.token()
        later = self.token(NOW + timedelta(seconds=1))
        self.activate(later)
        with self.assertRaises(ValueError):
            self.activate(earlier)

    def test_07_equal_timestamp_is_allowed_for_other_contact(self):
        one = self.token(contact="contact-1")
        two = self.token(contact="contact-2")
        self.assertTrue(self.activate(one, contact="contact-1")["activated"])
        self.assertTrue(self.activate(two, contact="contact-2")["activated"])

    def test_08_equal_timestamp_is_allowed_for_other_clinic(self):
        one = self.token(clinic="demo-a")
        two = self.token(clinic="demo-b")
        self.assertTrue(self.activate(one, clinic="demo-a")["activated"])
        self.assertTrue(self.activate(two, clinic="demo-b")["activated"])

    def test_09_concurrent_equal_timestamp_only_one_becomes_active(self):
        tokens = [self.token() for _ in range(6)]
        def attempt(t):
            try:
                self.activate(t)
                return t
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            winners = [w for w in pool.map(attempt, tokens) if w is not None]
        self.assertEqual(len(winners), 1)
        self.assertTrue(self.reply(winners[0])["first_reply_registered"])

    def test_10_replayed_older_generation_never_reactivates(self):
        old = self.token()
        recent = self.token(NOW + timedelta(seconds=2))
        self.activate(old)
        self.activate(recent)
        with self.assertRaises(PermissionError):
            self.activate(old)

    def test_11_ambiguous_tie_cannot_use_legacy_reply_route(self):
        first, second = self.token(), self.token()
        self.activate(first)
        with self.assertRaises(ValueError):
            self.activate(second)
        with self.assertRaises(PermissionError):
            self.ledger.receive_demo_reply(
                token=second, menu=menu(), reply_id="day:1",
                clinic_id="demo-a", contact_reference="synthetic-contact",
                now=NOW + timedelta(seconds=5), signing_secret=KEY)

    def test_12_rejected_tie_does_not_record_reply_or_charge(self):
        first, second = self.token(), self.token()
        self.activate(first)
        with self.assertRaises(ValueError):
            self.activate(second)
        self.assertEqual(self.ledger.count(clinic_id="demo-a"), 0)
        reply = self.reply(first)
        self.assertEqual(reply["appointments_booked"], 0)
        self.assertEqual(reply["provider_messages_sent"], 0)
        self.assertEqual(reply["billable_patients"], 0)


if __name__ == "__main__":
    unittest.main()
