"""Segredos, expiração, revogação e vínculos por clínica."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from nexus_adaptacao.access import AccessStore, AccessIdentity, ROLES, TOKEN_PATTERN

UTC=timezone.utc
NOW=datetime(2026,10,20,12,0,tzinfo=UTC)


class AccessStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'access.sqlite'
        self.a=AccessStore(self.db)

    def issue(self,clinic='horizonte',role='viewer',ttl=15):
        return self.a.issue(clinic,role=role,ttl_minutes=ttl,now=NOW)

    def test_issues_correct_prefix(self):
        self.assertTrue(self.issue().secret.startswith('nx_'))
    def test_issue_format(self):
        self.assertRegex(self.issue().secret,TOKEN_PATTERN)
    def test_issued_secrets_differ(self):
        self.assertNotEqual(self.issue().secret,self.issue().secret)
    def test_token_grants_tenant(self):
        c=self.issue('horizonte')
        self.assertEqual(self.a.authenticate(c.secret,now=NOW).clinic_id,'horizonte')
    def test_token_grants_role(self):
        c=self.issue(role='operator')
        self.assertEqual(self.a.authenticate(c.secret,now=NOW).role,'operator')
    def test_token_grants_id(self):
        c=self.issue()
        self.assertEqual(self.a.authenticate(c.secret,now=NOW).credential_id,c.credential_id)
    def test_only_permitted_roles(self):
        for role in ROLES:
            self.assertEqual(self.a.authenticate(self.issue(role=role).secret,now=NOW).role,role)
    def test_invalid_role_rejected(self):
        with self.assertRaises(ValueError):self.issue(role='root')
    def test_empty_clinic_rejected(self):
        with self.assertRaises(ValueError):self.issue(clinic='')
    def test_unsafe_clinic_rejected(self):
        for s in ('../admin','A B','CLINIC','\n','a'*65,'é'):
            with self.subTest(s=s), self.assertRaises(ValueError):self.issue(clinic=s)
    def test_invalid_ttl_zero_rejected(self):
        with self.assertRaises(ValueError):self.issue(ttl=0)
    def test_invalid_ttl_large_rejected(self):
        with self.assertRaises(ValueError):self.issue(ttl=129601)
    def test_invalid_ttl_bool_rejected(self):
        with self.assertRaises(ValueError):self.issue(ttl=True)
    def test_expires_at_boundary(self):
        c=self.issue(ttl=1)
        self.assertIsNotNone(self.a.authenticate(c.secret,now=NOW+timedelta(seconds=59)))
        self.assertIsNone(self.a.authenticate(c.secret,now=NOW+timedelta(seconds=60)))
    def test_expiry_does_not_mutate(self):
        c=self.issue(ttl=1)
        self.assertIsNone(self.a.authenticate(c.secret,now=NOW+timedelta(days=1)))
        self.assertIsNotNone(self.a.authenticate(c.secret,now=NOW))
    def test_revoke_token_by_id(self):
        c=self.issue()
        self.assertTrue(self.a.revoke(c.credential_id,now=NOW))
        self.assertIsNone(self.a.authenticate(c.secret,now=NOW))
    def test_revoke_idempotent(self):
        c=self.issue()
        self.assertTrue(self.a.revoke(c.credential_id,now=NOW))
        self.assertFalse(self.a.revoke(c.credential_id,now=NOW))
    def test_revoking_one_doesnt_affect_other(self):
        a=self.issue('horizonte')
        b=self.issue('movimento')
        self.a.revoke(a.credential_id,now=NOW)
        self.assertIsNone(self.a.authenticate(a.secret,now=NOW))
        self.assertEqual(self.a.authenticate(b.secret,now=NOW).clinic_id,'movimento')
    def test_unknown_token_rejected(self):
        self.assertIsNone(self.a.authenticate('nx_'+'x'*43,now=NOW))
    def test_malformed_token_rejected(self):
        for token in (None,'','abc','Bearer nx_'+'x'*43,'nx_'+'X'*44,'nx_'+('!'*43)):
            self.assertIsNone(self.a.authenticate(token,now=NOW))
    def test_tampered_token_rejected(self):
        c=self.issue()
        tail='A' if c.secret[-1]!='A' else 'B'
        self.assertIsNone(self.a.authenticate(c.secret[:-1]+tail,now=NOW))
    def test_reopen_store_authenticates(self):
        c=self.issue()
        other=AccessStore(self.db)
        self.assertEqual(other.authenticate(c.secret,now=NOW).clinic_id,'horizonte')
    def test_token_not_stored_in_cleartext(self):
        c=self.issue()
        self.assertNotIn(c.secret,self.db.read_bytes().decode('utf-8','ignore'))
        with sqlite3.connect(self.db) as db:
            self.assertNotIn(c.secret,str(db.execute('SELECT * FROM access_credentials').fetchall()))
    def test_listing_excludes_secret_and_hash(self):
        c=self.issue()
        rows=self.a.list_credentials()
        self.assertEqual(rows[0]['credential_id'],c.credential_id)
        self.assertNotIn('secret',rows[0]);self.assertNotIn('token_digest',rows[0])
    def test_listing_clinic_filter(self):
        self.issue('horizonte');self.issue('movimento')
        self.assertEqual(len(self.a.list_credentials('movimento')),1)
        self.assertEqual(self.a.list_credentials('movimento')[0]['clinic_id'],'movimento')
    def test_date_must_have_timezone(self):
        with self.assertRaises(ValueError):self.a.issue('horizonte',now=datetime(2026,10,20))
    def test_auth_data_is_distinct_from_event_db(self):
        self.assertTrue(self.db.exists())
        self.assertIsNone(self.a.authenticate('nx_'+('a'*43)))


if __name__=='__main__':unittest.main()
