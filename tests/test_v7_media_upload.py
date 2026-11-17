"""Disposable PostgreSQL verifies committed claims across provider failures."""
import hashlib
import os
from pathlib import Path
import unittest

from scripts.v7_private_media_upload import upload_once
from scripts.v7_reviewed_media import ReviewedAsset
from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult

DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class UploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with cls.connect() as c:
            if c.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise PermissionError('Disposable database required')
            if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                c.execute('CREATE ROLE nexus_v6_runtime NOLOGIN')
            c.execute((ROOT/'migrations/v6_independent_test_schema.sql').read_text())
            c.execute((ROOT/'migrations/v7_conversation.sql').read_text())

    @classmethod
    def connect(cls):
        return cls.psycopg.connect(DSN)

    def setUp(self):
        with self.connect() as c:
            c.execute('TRUNCATE nexus_v7_test.media_assets')
        data = b'provider-test-only'
        self.asset = ReviewedAsset('welcome','audio',hashlib.sha256(data).hexdigest(),data)
        self.calls = []

    def provider(self, asset):
        self.calls.append(asset)
        # A separate connection must already see the claim before provider I/O.
        with self.connect() as c:
            self.assertEqual(c.execute('SELECT state FROM nexus_v7_test.media_assets').fetchone(),('ATTEMPTED',))
        return GraphResult('accepted','123456789',None)

    def test_ready_replay_does_not_upload_again(self):
        self.assertEqual(upload_once(self.connect,self.asset,self.provider,lambda:True),'READY')
        self.assertEqual(upload_once(self.connect,self.asset,self.provider,lambda:True),'EXISTING_READY')
        self.assertEqual(len(self.calls),1)

    def test_timeout_is_persisted_and_never_retried(self):
        def timeout(asset):
            self.provider(asset)
            raise TimeoutError()
        self.assertEqual(upload_once(self.connect,self.asset,timeout,lambda:True),'UNKNOWN')
        self.assertEqual(upload_once(self.connect,self.asset,self.provider,lambda:True),'HELD_EXISTING')
        self.assertEqual(len(self.calls),1)

    def test_revocation_after_claim_prevents_provider_call(self):
        checks = iter((True,False))
        self.assertEqual(upload_once(self.connect,self.asset,self.provider,lambda:next(checks)),'UNKNOWN')
        self.assertEqual(self.calls,[])
        self.assertEqual(upload_once(self.connect,self.asset,self.provider,lambda:True),'HELD_EXISTING')

    def test_modified_bytes_never_claim_or_upload(self):
        bad = ReviewedAsset('welcome','audio',self.asset.sha256,b'changed')
        with self.assertRaises(PermissionError):
            upload_once(self.connect,bad,self.provider,lambda:True)
        with self.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM nexus_v7_test.media_assets').fetchone(),(0,))


if __name__ == '__main__':
    unittest.main()
