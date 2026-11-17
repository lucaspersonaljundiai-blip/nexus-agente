"""Real disposable PostgreSQL containment, including uncertain V7 sends."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import v7_private_driver as driver

DSN=os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
ROOT=Path(__file__).resolve().parents[1]
RUN='nia-v6-v7-stop-disposable'
LOCATOR=b'p'*32


@unittest.skipUnless(DSN,'Disposable PostgreSQL DSN not configured')
class StopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg=psycopg
        with cls.connect() as c:
            if c.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                raise PermissionError('Disposable database required')
            if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                c.execute('CREATE ROLE nexus_v6_runtime NOLOGIN')
            c.execute((ROOT/'migrations/v6_independent_test_schema.sql').read_text())
            c.execute((ROOT/'migrations/v7_conversation.sql').read_text())
            if c.execute("SELECT to_regclass('nexus_v6_google_write_policy_v1.policies')").fetchone()==(None,):
                from nexus_integrado.nexus_adaptacao.google_write_policy_pg import SCHEMA_SQL
                c.execute(SCHEMA_SQL.replace('nexus_google_write_policy_v1','nexus_v6_google_write_policy_v1'))

    @classmethod
    def connect(cls): return cls.psycopg.connect(DSN)

    def setUp(self):
        with self.connect() as c:
            c.execute('TRUNCATE nexus_v6_test.runs CASCADE')
            c.execute('DELETE FROM nexus_v6_google_write_policy_v1.policies')
            c.execute('INSERT INTO nexus_v6_test.runs '
                '(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) '
                "VALUES(%s,'clinic','test-calendar',clock_timestamp()-interval '1 minute',"
                "clock_timestamp()+interval '19 minutes',clock_timestamp()+interval '20 minutes','RUNNING',TRUE,TRUE,TRUE)",(RUN,))
            times=c.execute('SELECT opens_at,closes_at,authority_until FROM nexus_v6_test.runs WHERE run_id=%s',(RUN,)).fetchone()
            self.config=SimpleNamespace(run_id=RUN,opens_at=times[0],closes_at=times[1],authority_until=times[2])
            self.revision=c.execute('INSERT INTO nexus_v6_google_write_policy_v1.policies '
                '(binding_hash,revision,valid_until,create_authorized,key_id,nonce,ciphertext) '
                "VALUES(%s,1,clock_timestamp()+interval '1 hour',TRUE,'test',%s,%s) RETURNING revision",
                (LOCATOR,b'n'*12,b'test')).fetchone()[0]
        self.env={'NEXUS_V6_PRIVATE_PILOT_APPROVED':'YES','RENDER_SERVICE_ID':driver.WORKER}

    def stop(self, revision=None):
        with patch.object(driver,'owner_connection',side_effect=lambda env:self.connect()), \
                patch.object(driver,'enrollment_payload',return_value=(LOCATOR,{})):
            return driver.stop_once(self.env,self.config,{'clinic_id':'clinic','calendar_id':'test-calendar'},
                policy_revision=self.revision if revision is None else revision)

    def state(self):
        with self.connect() as c:
            row=c.execute('SELECT fence_state,relay_enabled FROM nexus_v6_test.runs WHERE run_id=%s',(RUN,)).fetchone()
            grant=c.execute('SELECT create_authorized FROM nexus_v6_google_write_policy_v1.policies WHERE binding_hash=%s',(LOCATOR,)).fetchone()
            return row,grant

    def test_clean_run_closes_and_revokes_only_its_grant(self):
        self.assertEqual(self.stop(),'V7_RUN_CLOSED_CREATE_DISABLED')
        self.assertEqual(self.state(),(('CLOSED',False),(False,)))

    def test_uncertain_v7_send_holds_run_and_disables_create(self):
        with self.connect() as c:
            c.execute('INSERT INTO nexus_v7_test.conversations(run_id,clinic_id,sender_digest,state_json) '
                "VALUES(%s,'clinic',%s,'{}')",(RUN,'a'*64))
            c.execute('INSERT INTO nexus_v7_test.outbox '
                '(run_id,clinic_id,sender_digest,revision,stage,kind,payload_digest,state,claimed_at) '
                "VALUES(%s,'clinic',%s,0,'welcome','text',%s,'UNKNOWN',clock_timestamp())",(RUN,'a'*64,'b'*64))
        self.assertEqual(self.stop(),'V7_RUN_HELD_RECONCILIATION_REQUIRED')
        self.assertEqual(self.state(),(('HOLD',False),(False,)))

    def test_changed_policy_is_not_revoked_but_run_is_contained(self):
        self.assertEqual(self.stop(self.revision+1),'V7_RUN_HELD_POLICY_CHANGED_REVIEW')
        self.assertEqual(self.state(),(('HOLD',False),(True,)))


if __name__=='__main__': unittest.main()
