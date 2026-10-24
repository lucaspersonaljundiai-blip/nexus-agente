"""SQLite-local persistence checks; no providers, patients or network."""
import sqlite3
import tempfile
from pathlib import Path
import unittest

from nexus_adaptacao.pilot_slot_policy import (
    automatic_menu_allowed, bootstrap_single_slot, single_slot_required)


class SingleSlotStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'policy.sqlite'

    def connect(self):
        return sqlite3.connect(self.path)

    def test_new_clinic_is_legacy_until_explicit_opt_in(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a')
            self.assertFalse(single_slot_required(db, 'a'))

    def test_opt_in_survives_new_connection_and_omitted_flag(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a', enforce=True)
            bootstrap_single_slot(db, 'a')
        with self.connect() as db:
            self.assertTrue(single_slot_required(db, 'a'))
            bootstrap_single_slot(db, 'a')
            self.assertTrue(single_slot_required(db, 'a'))

    def test_opt_in_is_monotonic(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a', enforce=True)
            bootstrap_single_slot(db, 'a', enforce=False)
            self.assertTrue(single_slot_required(db, 'a'))

    def test_clinics_do_not_share_policy(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a', enforce=True)
            self.assertFalse(single_slot_required(db, 'b'))

    def test_rollback_does_not_persist_opt_in(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            bootstrap_single_slot(db, 'a', enforce=True)
            self.assertTrue(single_slot_required(db, 'a'))
            db.rollback()
        with self.connect() as db:
            self.assertFalse(single_slot_required(db, 'a'))

    def test_strict_policy_rejects_legacy_multislot_automatic_menu(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a', enforce=True)
            self.assertFalse(automatic_menu_allowed(db, 'a', initiator='nexus',
                                                    option_ids=('d1', 'extra')))
            self.assertTrue(automatic_menu_allowed(db, 'a', initiator='nexus',
                                                   option_ids=('d1',)))

    def test_patient_request_is_not_an_automatic_invitation(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a', enforce=True)
            self.assertTrue(automatic_menu_allowed(db, 'a', initiator='patient',
                                                   option_ids=('d1', 'extra')))

    def test_legacy_clinic_permits_multiple_automatic_options(self):
        with self.connect() as db:
            bootstrap_single_slot(db, 'a')
            self.assertTrue(automatic_menu_allowed(db, 'a', initiator='nexus',
                                                   option_ids=('d1', 'extra')))

    def test_false_boolean_like_values_rejected(self):
        with self.connect() as db:
            for invalid in (1, 0, None, 'yes'):
                with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                    bootstrap_single_slot(db, 'a', enforce=invalid)


if __name__ == '__main__':
    unittest.main()
