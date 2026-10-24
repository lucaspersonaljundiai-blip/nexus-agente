"""Fictitious patient tokens; local SQLite only; no provider interactions."""
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from nexus_adaptacao.pilot_contact_policy import bootstrap_contact_budget, reserve_contact

NOW = datetime(2031, 5, 2, 12, 0, tzinfo=timezone.utc)


class ContactBudgetSQLiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'pilot.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        bootstrap_contact_budget(self.db, 'clinic-a', max_daily=1)
        self.db.commit()

    def reserve(self, offer, *, patient='p1', clinic='clinic-a', now=NOW):
        return reserve_contact(self.db, clinic, patient, offer, now=now)

    def test_one_invitation_per_patient_local_day(self):
        self.assertTrue(self.reserve('o1'))
        self.assertFalse(self.reserve('o2'))
        self.assertTrue(self.reserve('o3', patient='p2'))

    def test_replay_and_restart_consume_once(self):
        self.assertTrue(self.reserve('o1'))
        self.db.commit()
        with sqlite3.connect(self.path) as reopened:
            self.assertTrue(reserve_contact(reopened, 'clinic-a', 'p1', 'o1', now=NOW))
            self.assertFalse(reserve_contact(reopened, 'clinic-a', 'p1', 'o2', now=NOW))
            self.assertEqual(reopened.execute('SELECT COUNT(*) FROM cascade_contact_attempts').fetchone()[0], 1)

    def test_new_local_day_releases_budget(self):
        self.assertTrue(self.reserve('o1'))
        self.assertTrue(self.reserve('o2', now=NOW+timedelta(days=1)))

    def test_day_boundary_uses_clinic_timezone(self):
        first = datetime(2031, 5, 3, 2, 59, tzinfo=timezone.utc)
        second = first + timedelta(minutes=2)
        self.assertTrue(self.reserve('o1', now=first))
        self.assertTrue(self.reserve('o2', now=second))

    def test_opt_in_is_per_clinic(self):
        bootstrap_contact_budget(self.db, 'clinic-b', max_daily=2)
        self.assertTrue(self.reserve('same-id'))
        self.assertTrue(self.reserve('same-id', clinic='clinic-b'))
        self.assertTrue(self.reserve('another', clinic='clinic-b'))
        self.assertFalse(self.reserve('third', clinic='clinic-b'))

    def test_policy_reduction_does_not_reject_original_replay(self):
        bootstrap_contact_budget(self.db, 'clinic-a', max_daily=1)
        self.assertTrue(self.reserve('o1'))
        self.assertTrue(self.reserve('o1'))
        with self.assertRaises(ValueError):
            bootstrap_contact_budget(self.db, 'clinic-a', max_daily=2)

    def test_rollback_reverts_claim(self):
        self.db.execute('BEGIN')
        self.assertTrue(self.reserve('o1'))
        self.db.rollback()
        self.assertTrue(self.reserve('o2'))

    def test_mismatched_reused_offer_fails_closed(self):
        self.assertTrue(self.reserve('o1'))
        with self.assertRaisesRegex(ValueError, 'reused'):
            self.reserve('o1', patient='p2')

    def test_no_opt_in_is_legacy_compatible(self):
        bootstrap_contact_budget(self.db, 'legacy')
        self.assertTrue(self.reserve('o1', clinic='legacy'))
        self.assertTrue(self.reserve('o2', clinic='legacy'))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cascade_contact_attempts WHERE clinic_id='legacy'").fetchone()[0], 0)

    def test_invalid_config_and_time_are_rejected(self):
        for val in (True, 0, 21, '2', 1.2):
            with self.subTest(value=val), self.assertRaises(ValueError):
                bootstrap_contact_budget(self.db, 'other', max_daily=val)
        with self.assertRaises(ValueError):
            self.reserve('o1', now=datetime(2031, 5, 2))
        with self.assertRaises(ValueError):
            bootstrap_contact_budget(self.db, 'other', max_daily=1, timezone_name='Invalid/Zone')


    def test_previous_day_offer_cannot_bypass_today_full_quota(self):
        late = datetime(2031, 5, 2, 23, 50, tzinfo=timezone(timedelta(hours=-3)))
        tomorrow = late + timedelta(minutes=11)
        self.assertTrue(self.reserve('yesterday', now=late))
        self.assertTrue(self.reserve('today', now=tomorrow))
        self.assertFalse(self.reserve('yesterday', now=tomorrow))
        self.assertEqual(self.db.execute(
            'SELECT offer_id,local_day FROM cascade_contact_attempts ORDER BY local_day'
        ).fetchall(), [('yesterday', '2031-05-02'), ('today', '2031-05-03')])
        self.assertEqual(self.db.execute(
            'SELECT count(*) FROM cascade_contact_retries_by_day').fetchone()[0], 0)

    def test_cross_midnight_retry_uses_today_one_quota_and_survives_restart(self):
        late = datetime(2031, 5, 2, 23, 50, tzinfo=timezone(timedelta(hours=-3)))
        tomorrow = late + timedelta(minutes=11)
        self.assertTrue(self.reserve('yesterday', now=late))
        self.assertTrue(self.reserve('yesterday', now=tomorrow))
        self.assertTrue(self.reserve('yesterday', now=tomorrow))
        self.assertFalse(self.reserve('another', now=tomorrow))
        self.db.commit()
        with sqlite3.connect(self.path) as reopened:
            self.assertTrue(reserve_contact(reopened, 'clinic-a', 'p1', 'yesterday', now=tomorrow))
            self.assertFalse(reserve_contact(reopened, 'clinic-a', 'p1', 'another', now=tomorrow))
            self.assertEqual(reopened.execute(
                'SELECT offer_id,local_day FROM cascade_contact_retries_by_day'
            ).fetchall(), [('yesterday', '2031-05-03')])
            self.assertEqual(reopened.execute(
                'SELECT local_day FROM cascade_contact_attempts WHERE offer_id=?',
                ('yesterday',)).fetchone(), ('2031-05-02',))

    def test_cross_midnight_retry_rolls_back_without_consuming_today(self):
        late = datetime(2031, 5, 2, 23, 50, tzinfo=timezone(timedelta(hours=-3)))
        tomorrow = late + timedelta(minutes=11)
        self.assertTrue(self.reserve('yesterday', now=late))
        self.db.commit()
        self.db.execute('BEGIN')
        self.assertTrue(self.reserve('yesterday', now=tomorrow))
        self.db.rollback()
        self.assertTrue(self.reserve('fresh-today', now=tomorrow))
        self.assertFalse(self.reserve('yesterday', now=tomorrow))

if __name__ == '__main__':
    unittest.main()
