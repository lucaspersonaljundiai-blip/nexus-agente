"""Revisioned local-only pause switch and one-use management grant tests.

All secrets/clinics are fictional. Real identity, sessions, Meta, Google,
billing or patient data do not participate.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.operator_demo_access import (
    OfflineDemoPauseRegistry, guarded_fictional_preflight)
from tests.test_operator_demo_access import (
    NOW, CLINIC, OTHER, KEY, grant, fictitious_preflight)


class PauseRevisionTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name)/"pause.sqlite3"
        self.registry = OfflineDemoPauseRegistry(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def change(self, paused, *, token=None, clinic=CLINIC, at=NOW):
        return self.registry.change_pause(
            clinic_id=clinic, paused=paused,
            grant=token if token is not None else grant(
                clinic=clinic, action="manage_pause", issued_at=at),
            now=at, secret=KEY)

    def review(self, *, token=None):
        return self.registry.require_active(
            clinic_id=CLINIC, grant=token or grant(), now=NOW, secret=KEY)

    def preflight(self, *, token=None):
        return guarded_fictional_preflight(
            operator_grant=token or grant(), registry=self.registry,
            grant_secret=KEY, **fictitious_preflight())

    def test_unregistered_clinic_blocked_by_default(self):
        with self.assertRaises(PermissionError):
            self.review()

    def test_first_activation_starts_revision_one(self):
        r=self.change(False)
        self.assertEqual(r["revision"],1)
        self.assertTrue(r["one_time_management_grant_consumed"])
        self.assertEqual(self.review()["pause_revision"],1)

    def test_pause_increments_revision(self):
        self.change(False)
        paused=self.change(True)
        self.assertEqual(paused["revision"],2)
        with self.assertRaises(PermissionError):
            self.review()

    def test_same_grant_cannot_resume_twice(self):
        t=grant(action="manage_pause")
        self.change(False,token=t)
        with self.assertRaises(PermissionError):
            self.change(False,token=t)
        self.assertEqual(self.review()["pause_revision"],1)

    def test_grant_cannot_toggle_pause_and_resume(self):
        t=grant(action="manage_pause")
        self.change(True,token=t)
        with self.assertRaises(PermissionError):
            self.change(False,token=t)
        with self.assertRaises(PermissionError):
            self.review()

    def test_replayed_grant_after_restart_denied(self):
        t=grant(action="manage_pause")
        self.change(False,token=t)
        self.registry=OfflineDemoPauseRegistry(self.path)
        with self.assertRaises(PermissionError):
            self.change(True,token=t)
        self.assertEqual(self.review()["pause_revision"],1)

    def test_old_unspent_resume_grant_cannot_override_new_pause(self):
        stale=grant(action="manage_pause",issued_at=NOW)
        self.change(True,at=NOW+timedelta(seconds=2))
        with self.assertRaises(PermissionError):
            self.change(False,token=stale,at=NOW+timedelta(seconds=3))
        with self.assertRaises(PermissionError):
            self.registry.require_active(
                clinic_id=CLINIC,grant=grant(),now=NOW,secret=KEY)

    def test_duplicate_grant_has_no_extra_audit_event(self):
        t=grant(action="manage_pause")
        self.change(False,token=t)
        with self.assertRaises(PermissionError):
            self.change(True,token=t)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nexus_demo_pause_audit").fetchone()[0],1)

    def test_pause_audit_records_state_revisions(self):
        self.change(False)
        self.change(True)
        self.change(False)
        with sqlite3.connect(self.path) as db:
            rows=db.execute(
                "SELECT revision,paused FROM nexus_demo_pause_audit "
                "WHERE clinic_id=? ORDER BY revision",(CLINIC,)).fetchall()
        self.assertEqual(rows,[(1,0),(2,1),(3,0)])

    def test_clinic_isolation_revision_and_audit(self):
        self.change(False)
        self.change(True,clinic=OTHER)
        with sqlite3.connect(self.path) as db:
            x=db.execute("SELECT COUNT(*) FROM nexus_demo_pause_audit "
                         "WHERE clinic_id=?",(CLINIC,)).fetchone()[0]
            y=db.execute("SELECT COUNT(*) FROM nexus_demo_pause_audit "
                         "WHERE clinic_id=?",(OTHER,)).fetchone()[0]
        self.assertEqual((x,y),(1,1))
        self.assertEqual(self.review()["pause_revision"],1)

    def test_no_raw_grants_in_audit(self):
        t=grant(action="manage_pause")
        self.change(False,token=t)
        raw=self.path.read_bytes()
        self.assertNotIn(t.encode(),raw)
        self.assertNotIn(KEY,raw)
        self.assertNotIn(b"motivo_consulta",raw)

    def test_new_readonly_grant_can_be_reused(self):
        self.change(False)
        t=grant()
        self.assertEqual(self.review(token=t)["pause_revision"],1)
        self.assertEqual(self.review(token=t)["pause_revision"],1)

    def test_multiple_admin_grants_for_same_state_advance_revision(self):
        self.change(True)
        self.change(True)
        with sqlite3.connect(self.path) as db:
            row=db.execute("SELECT revision FROM nexus_demo_pause "
                           "WHERE clinic_id=?",(CLINIC,)).fetchone()
        self.assertEqual(row[0],2)

    def test_concurrent_same_grant_consumed_once(self):
        t=grant(action="manage_pause")
        def work(_):
            try:
                return self.change(False,token=t)
            except PermissionError:
                return None
        with ThreadPoolExecutor(max_workers=5) as pool:
            rows=list(pool.map(work,range(9)))
        self.assertEqual(sum(row is not None for row in rows),1)
        self.assertEqual(self.review()["pause_revision"],1)

    def test_concurrent_distinct_grants_no_lost_revisions(self):
        tokens=[grant(action="manage_pause") for _ in range(8)]
        with ThreadPoolExecutor(max_workers=5) as pool:
            rows=list(pool.map(lambda t:self.change(True,token=t),tokens))
        self.assertEqual(sorted(x["revision"] for x in rows),list(range(1,9)))

    def test_pause_during_preflight_blocks_result(self):
        self.change(False)
        def malicious_side_effect(**_):
            self.change(True)
            return {"security_screen":{}}
        with patch("nexus_adaptacao.operator_demo_access.assess_five_fronts_pilot_preflight",
                   side_effect=malicious_side_effect):
            with self.assertRaises(PermissionError):
                self.preflight()

    def test_pause_then_resume_mid_preflight_still_invalidates_result(self):
        self.change(False)
        def side_effect(**_):
            self.change(True)
            self.change(False)
            return {"security_screen":{}}
        with patch("nexus_adaptacao.operator_demo_access.assess_five_fronts_pilot_preflight",
                   side_effect=side_effect):
            with self.assertRaises(PermissionError):
                self.preflight()
        self.assertEqual(self.review()["pause_revision"],3)

    def test_unchanged_pause_allows_fictional_preflight_only(self):
        self.change(False)
        result=self.preflight()
        self.assertFalse(result["real_pilot_authorized"])
        self.assertEqual(result["operator_access"]["pause_revision"],1)
        self.assertFalse(result["operator_access"]["login_or_identity_provider_verified_here"])
        self.assertEqual(result["appointments_created"],0)
        self.assertEqual(result["patients_invoiced"],0)
        self.assertFalse(result["proposal_to_contact_sent"])

    def test_legacy_db_revision_migrates_without_destroying_pause(self):
        p=Path(self.tmp.name)/"legacy.sqlite3"
        with sqlite3.connect(p) as db:
            db.execute("CREATE TABLE nexus_demo_pause "
                       "(clinic_id TEXT PRIMARY KEY,paused INTEGER NOT NULL,"
                       "changed_at TEXT NOT NULL)")
            db.execute("INSERT INTO nexus_demo_pause VALUES (?,?,?)",
                       (CLINIC,0,NOW.isoformat()))
        registry=OfflineDemoPauseRegistry(p)
        before=registry.require_active(
            clinic_id=CLINIC,grant=grant(),now=NOW,secret=KEY)
        self.assertEqual(before["pause_revision"],0)
        after=registry.change_pause(clinic_id=CLINIC,paused=True,
                                    grant=grant(action="manage_pause"),
                                    now=NOW,secret=KEY)
        self.assertEqual(after["revision"],1)
        with self.assertRaises(PermissionError):
            registry.require_active(clinic_id=CLINIC,grant=grant(),
                                    now=NOW,secret=KEY)

    def test_expired_grant_not_consumed_or_audited(self):
        old=grant(action="manage_pause")
        with self.assertRaises(PermissionError):
            self.change(False,token=old,at=NOW+timedelta(minutes=6))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nexus_demo_pause_grants_used").fetchone()[0],0)

    def test_manager_cannot_force_resume_and_has_no_audit(self):
        self.change(True)
        with self.assertRaises(PermissionError):
            self.change(False,token=grant(role="manager"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nexus_demo_pause_audit").fetchone()[0],1)


if __name__=="__main__":
    main()
