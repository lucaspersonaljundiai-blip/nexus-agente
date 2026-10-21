"""Tenant-bound administration of fictitious NEXUS local credentials.

No network exposure, real accounts, provider tokens, or patient information.
The legacy issue/revoke/list helpers are trusted local fixture/bootstrap APIs;
only the *_scoped_* APIs are modeled for an authenticated future admin facade.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore, AccessIdentity

NOW = datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc)


class ScopedCredentialAdminTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "access.sqlite"
        self.store = AccessStore(self.path)
        self.admin_a = self.store.issue(
            "clinic-a", role="clinic_admin", now=NOW)
        self.admin_b = self.store.issue(
            "clinic-b", role="clinic_admin", now=NOW)
        self.operator_a = self.store.issue(
            "clinic-a", role="operator", now=NOW)
        self.viewer_a = self.store.issue(
            "clinic-a", role="viewer", now=NOW)

    def issue(self, token=None, *, role="viewer", now=NOW, ttl_minutes=60):
        return self.store.issue_scoped_credential(
            admin_token=token if token is not None else self.admin_a.secret,
            role=role, ttl_minutes=ttl_minutes, now=now)

    def revoke(self, target_id, token=None, *, now=NOW):
        return self.store.revoke_scoped_credential(
            admin_token=token if token is not None else self.admin_a.secret,
            credential_id=target_id, now=now)

    def listing(self, token=None, *, now=NOW):
        return self.store.list_scoped_credentials(
            admin_token=token if token is not None else self.admin_a.secret,
            now=now)

    def audit(self, token=None, *, now=NOW):
        return self.store.list_scoped_admin_audit(
            admin_token=token if token is not None else self.admin_a.secret,
            now=now)

    def test_admin_can_issue_viewer_only_to_own_clinic(self):
        issued = self.issue(role="viewer")
        identity = self.store.authenticate(issued.secret,now=NOW)
        self.assertEqual((identity.clinic_id,identity.role),("clinic-a","viewer"))
        self.assertTrue(issued.secret.startswith("nx_"))

    def test_admin_can_issue_operator_only_to_own_clinic(self):
        issued = self.issue(role="operator")
        self.assertEqual(self.store.authenticate(issued.secret,now=NOW).clinic_id,
                         "clinic-a")
        self.assertEqual(self.store.authenticate(issued.secret,now=NOW).role,
                         "operator")

    def test_admin_can_issue_other_admin_to_same_clinic(self):
        issued = self.issue(role="clinic_admin")
        self.assertEqual(self.store.authenticate(issued.secret,now=NOW).clinic_id,
                         "clinic-a")
        self.assertEqual(self.store.authenticate(issued.secret,now=NOW).role,
                         "clinic_admin")

    def test_other_admin_can_issue_only_to_their_clinic(self):
        issued = self.issue(token=self.admin_b.secret)
        self.assertEqual(self.store.authenticate(issued.secret,now=NOW).clinic_id,
                         "clinic-b")

    def test_operator_cannot_issue_any_role(self):
        with self.assertRaises(PermissionError):
            self.issue(token=self.operator_a.secret)

    def test_viewer_cannot_issue_any_role(self):
        with self.assertRaises(PermissionError):
            self.issue(token=self.viewer_a.secret)

    def test_forged_identity_dataclass_cannot_be_used_instead_of_token(self):
        forged = AccessIdentity("clinic-a","clinic_admin",
                                self.operator_a.credential_id,NOW+timedelta(hours=1))
        with self.assertRaises(PermissionError):
            self.issue(token=forged)

    def test_invalid_token_cannot_issue(self):
        with self.assertRaises(PermissionError):
            self.issue(token="nx_"+"x"*43)

    def test_revoked_admin_cannot_issue(self):
        self.store.revoke(self.admin_a.credential_id,now=NOW)
        with self.assertRaises(PermissionError):
            self.issue()

    def test_expired_admin_cannot_issue(self):
        with self.assertRaises(PermissionError):
            self.issue(now=NOW+timedelta(minutes=61))

    def test_admin_not_yet_issued_cannot_issue(self):
        with self.assertRaises(PermissionError):
            self.issue(now=NOW-timedelta(seconds=1))

    def test_invalid_role_or_ttl_does_not_create_credentials(self):
        baseline=len(self.listing())
        for role in ("owner","root",True,1,None):
            with self.subTest(role=role),self.assertRaises(ValueError):
                self.issue(role=role)
        for ttl in (True,False,0,-1,129601,"5"):
            with self.subTest(ttl=ttl),self.assertRaises(ValueError):
                self.issue(ttl_minutes=ttl)
        self.assertEqual(len(self.listing()),baseline)

    def test_admin_listing_only_own_clinic(self):
        rows=self.listing()
        self.assertEqual({r["clinic_id"] for r in rows},{"clinic-a"})
        self.assertEqual(len(rows),3)
        self.assertNotIn(self.admin_b.credential_id,{r["credential_id"] for r in rows})

    def test_other_admin_only_their_clinic(self):
        rows=self.listing(self.admin_b.secret)
        self.assertEqual({r["clinic_id"] for r in rows},{"clinic-b"})

    def test_operator_cannot_list_any_clinic(self):
        with self.assertRaises(PermissionError):
            self.listing(self.operator_a.secret)

    def test_viewer_cannot_list_any_clinic(self):
        with self.assertRaises(PermissionError):
            self.listing(self.viewer_a.secret)

    def test_expired_admin_cannot_list(self):
        with self.assertRaises(PermissionError):
            self.listing(now=NOW+timedelta(hours=2))

    def test_revoked_admin_cannot_list(self):
        self.store.revoke(self.admin_a.credential_id,now=NOW)
        with self.assertRaises(PermissionError):
            self.listing()

    def test_listing_has_no_token_or_digest(self):
        self.issue()
        for row in self.listing():
            self.assertNotIn("secret",row)
            self.assertNotIn("token_digest",row)
        self.assertNotIn(self.admin_a.secret,repr(self.listing()))

    def test_admin_can_revoke_own_clinic_credential(self):
        target=self.issue()
        self.assertTrue(self.revoke(target.credential_id))
        self.assertIsNone(self.store.authenticate(target.secret,now=NOW))

    def test_replayed_revocation_is_idempotent(self):
        target=self.issue()
        self.assertTrue(self.revoke(target.credential_id))
        self.assertFalse(self.revoke(target.credential_id))

    def test_other_clinic_credential_cannot_be_revoked(self):
        with self.assertRaises(LookupError):
            self.revoke(self.admin_b.credential_id)
        self.assertIsNotNone(self.store.authenticate(self.admin_b.secret,now=NOW))

    def test_unknown_and_foreign_id_use_same_error(self):
        with self.assertRaises(LookupError) as foreign:
            self.revoke(self.admin_b.credential_id)
        with self.assertRaises(LookupError) as unknown:
            self.revoke("a"*32)
        self.assertEqual(str(foreign.exception),str(unknown.exception))
        self.assertNotIn("clinic-b",str(foreign.exception))

    def test_viewer_operator_cannot_revoke(self):
        for token in (self.viewer_a.secret,self.operator_a.secret):
            with self.subTest(role=token[:2]),self.assertRaises(PermissionError):
                self.revoke(self.viewer_a.credential_id,token)

    def test_revoked_admin_cannot_revoke(self):
        self.store.revoke(self.admin_a.credential_id,now=NOW)
        with self.assertRaises(PermissionError):
            self.revoke(self.viewer_a.credential_id)

    def test_invalid_target_id_is_refused(self):
        for value in (None,False,"","0"*33,"../x","' OR 1=1 --"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.revoke(value)

    def test_self_revocation_immediately_revokes_admin(self):
        self.assertTrue(self.revoke(self.admin_a.credential_id))
        self.assertIsNone(self.store.authenticate(self.admin_a.secret,now=NOW))
        with self.assertRaises(PermissionError):
            self.listing()

    def test_concurrent_revoke_one_wins(self):
        target=self.issue()
        with ThreadPoolExecutor(max_workers=5) as pool:
            responses=list(pool.map(lambda _:self.revoke(target.credential_id),
                                    range(12)))
        self.assertEqual(sum(responses),1)
        self.assertEqual(sum(r["action"]=="revoke" for r in self.audit()),1)

    def test_issue_and_revoke_are_durably_audited(self):
        target=self.issue(role="operator")
        self.revoke(target.credential_id)
        events=[x for x in self.audit()
                if x["target_credential_id"]==target.credential_id]
        self.assertEqual({x["action"] for x in events},{"issue","revoke"})
        self.assertEqual({x["actor_credential_id"] for x in events},
                         {self.admin_a.credential_id})
        self.assertEqual({x["clinic_id"] for x in events},{"clinic-a"})

    def test_audit_is_partitioned_by_clinic(self):
        issued_a=self.issue()
        issued_b=self.issue(token=self.admin_b.secret)
        self.assertIn(issued_a.credential_id,
                      {x["target_credential_id"] for x in self.audit()})
        self.assertNotIn(issued_b.credential_id,
                         {x["target_credential_id"] for x in self.audit()})
        self.assertIn(issued_b.credential_id,
                      {x["target_credential_id"] for x in self.audit(self.admin_b.secret)})

    def test_only_admin_can_read_audit(self):
        for token in (self.viewer_a.secret,self.operator_a.secret):
            with self.assertRaises(PermissionError):
                self.audit(token)

    def test_reopen_store_preserves_scoped_revocation_and_audit(self):
        target=self.issue()
        self.revoke(target.credential_id)
        reopened=AccessStore(self.path)
        self.assertIsNone(reopened.authenticate(target.secret,now=NOW))
        self.assertEqual(
            len(reopened.list_scoped_admin_audit(
                admin_token=self.admin_a.secret,now=NOW)),2)

    def test_admin_api_never_writes_plaintext_tokens_to_database(self):
        target=self.issue()
        self.revoke(target.credential_id)
        blob=self.path.read_bytes()
        for token in (self.admin_a.secret,self.admin_b.secret,target.secret):
            self.assertNotIn(token.encode(),blob)

    def test_admin_audit_contains_no_secret_or_patient_data(self):
        self.issue()
        audit=self.audit()
        self.assertNotIn(self.admin_a.secret,repr(audit))
        self.assertNotIn("patient",repr(audit).lower())
        with sqlite3.connect(self.path) as db:
            fields=[row[1] for row in db.execute(
                "PRAGMA table_info(access_admin_audit)")]
        self.assertNotIn("token_digest",fields)
        self.assertNotIn("secret",fields)

    def test_scoped_issued_secret_does_not_appear_in_repr(self):
        issued = self.issue()
        self.assertNotIn(issued.secret, repr(issued))
        self.assertIn(issued.credential_id, repr(issued))

    def test_legacy_bootstrap_secret_does_not_appear_in_repr(self):
        issued = self.store.issue("clinic-a", role="operator", now=NOW)
        self.assertNotIn(issued.secret, repr(issued))

    def test_legacy_trusted_bootstrap_is_unchanged(self):
        self.assertIsNotNone(
            self.store.authenticate(self.viewer_a.secret,now=NOW))
        self.assertTrue(self.store.revoke(self.viewer_a.credential_id,now=NOW))
        self.assertIsNone(
            self.store.authenticate(self.viewer_a.secret,now=NOW))

    def test_invalid_naive_time_refused_without_writing(self):
        before=len(self.listing())
        with self.assertRaises(ValueError):
            self.issue(now=datetime(2026,10,21,13))
        self.assertEqual(len(self.listing()),before)


if __name__=="__main__":
    unittest.main()
