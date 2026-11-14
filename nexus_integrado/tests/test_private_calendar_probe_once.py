"""Exact private approval, response validation, and real PG replay/ACL tests."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import private_calendar_probe_once as probe
import test_private_read_controls_pg as pg


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 14, 3, tzinfo=timezone.utc)
        self.old = dict(refresh_token='r'*64, access_token='o'*64,
            granted_scopes=list(probe.WRITE_SCOPES), oauth_client_id=probe.CLIENT,
            clinic_id='unchanged', expires_at=self.now.isoformat())
        self.response = dict(access_token='a'*64, token_type='Bearer', expires_in=3600)

    def test_refresh_omitted_scope_preserves_exact_original_grant(self):
        new = probe.refreshed(self.old, self.response, self.now)
        self.assertEqual(new['refresh_token'], self.old['refresh_token'])
        self.assertEqual(new['expires_at'], (self.now+timedelta(hours=1)).isoformat())
        self.assertEqual(new['granted_scopes'], self.old['granted_scopes'])
        self.assertEqual(self.old['access_token'], 'o'*64)

    def test_returned_rotation_preserved_and_other_binding_immutable(self):
        new = probe.refreshed(self.old, dict(self.response, refresh_token='z'*64), self.now)
        self.assertEqual(new['refresh_token'], 'z'*64)
        self.assertEqual({k:v for k,v in new.items() if k not in ('refresh_token','access_token','expires_at')},
            {k:v for k,v in self.old.items() if k not in ('refresh_token','access_token','expires_at')})

    def test_unexpected_missing_or_broader_scopes_are_rejected(self):
        for scope in ('', 'openid', ' '.join(probe.WRITE_SCOPES)+' extra',
                ' '.join(probe.WRITE_SCOPES)*2, ['openid']):
            with self.subTest(scope=scope), self.assertRaises(PermissionError):
                probe.refreshed(self.old, dict(self.response, scope=scope), self.now)

    def test_invalid_lifetime_token_and_type_are_rejected(self):
        for patch in (dict(expires_in=True), dict(expires_in=180), dict(expires_in=86401),
                dict(access_token='short'), dict(refresh_token=None), dict(token_type='Basic')):
            with self.subTest(patch=patch), self.assertRaises(PermissionError):
                probe.refreshed(self.old, dict(self.response, **patch), self.now)

    def test_only_fixed_test_intent_can_be_constructed(self):
        i = probe.intent()
        self.assertEqual(i.operation, 'create')
        self.assertIsNone(i.expected_etag)
        self.assertEqual(i.end-i.start, timedelta(minutes=5))
        self.assertEqual(i.start.isoformat(), '2026-11-14T13:00:00+00:00')
        self.assertEqual(i.event_id, probe.intent().event_id)


class CommitBoundaryTests(unittest.TestCase):
    """A failed COMMIT acknowledgment never permits a provider request/retry."""
    def setup_probe(self, fail_commit):
        from types import SimpleNamespace
        p = object.__new__(probe.PrivateProbe)
        p.i, p.owner, p.binding = probe.intent(), b'x'*32, b'b'*32
        now = datetime(2026, 11, 14, 3, tzinfo=timezone.utc)
        oldrow = (b'r'*32, b'e'*32, 'key', b'n'*12, b'cipher')
        p.custody = p.principal = lambda cur: None
        p.guard = lambda cur,state: now
        p.now = lambda cur: now
        p.credential = lambda cur: (oldrow, {'refresh_token':'r'*64}, b'r'*32, now-timedelta(hours=1))
        p.policy = lambda cur,reference: (1, now-timedelta(hours=1))
        p.cipher = SimpleNamespace(seal=lambda *args: ('key', b'n'*12, b'protected'))
        commits, rollbacks = [], []
        class Cursor:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self, sql, params=None): self.sql = sql
            def fetchone(self):
                if self.sql.startswith('SELECT NOT EXISTS'):
                    return (True,True) if 'operations)' in self.sql else (True,)
                return (probe.APPROVAL,)
        class Connection:
            def __enter__(self): return self
            def cursor(self): return Cursor()
            def __exit__(self, typ, value, tb):
                if typ is not None: rollbacks.append(True); return False
                commits.append(True)
                if len(commits) == fail_commit: raise RuntimeError('simulated lost COMMIT ACK')
        p.connect = Connection
        return p, commits, rollbacks

    def test_unknown_claim_commit_never_calls_google(self):
        p, commits, _ = self.setup_probe(1)
        with patch.object(probe,'refresh_once') as provider, self.assertRaises(RuntimeError):
            p.execute('private-client-secret')
        provider.assert_not_called()
        self.assertEqual(len(commits),1)

    def test_provider_timeout_keeps_claim_and_never_retries(self):
        p, commits, rollbacks = self.setup_probe(99)
        with patch.object(probe,'receipt'), patch.object(probe,'refresh_once',side_effect=TimeoutError) as provider:
            with self.assertRaises(TimeoutError): p.execute('private-client-secret')
        provider.assert_called_once()
        self.assertEqual((len(commits),len(rollbacks)),(1,1))

    def test_unknown_response_storage_commit_stops_before_credential_or_event(self):
        p, commits, _ = self.setup_probe(2)
        with patch.object(probe,'receipt'), patch.object(probe,'refresh_once',return_value={}) as provider:
            with self.assertRaises(RuntimeError): p.execute('private-client-secret')
        provider.assert_called_once()
        self.assertEqual(len(commits),2)


@unittest.skipIf(pg.BIN is None, 'Requires optional embedded-postgres test dependency')
class ProbePostgresTests(unittest.TestCase):
    setUp = pg.ControlsPostgresTests.setUp
    run_sql = pg.ControlsPostgresTests.run_sql

    def create(self):
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'
            + probe.DDL.replace('\n',' ')+'\n')

    def insert(self):
        self.run_sql("SET SESSION AUTHORIZATION nexus_inbox_teste;\n"
            "INSERT INTO nexus_private_calendar_probe_v1.runs(approval,intent_hash,event_id,opens_at,closes_at,owner_hash,state) "
            "VALUES('neo-private-one-event-20261114',repeat('a',64),repeat('b',64),now(),now()+interval '20 minutes',decode(repeat('01',32),'hex'),'refresh_claimed');\n")

    def reject(self, statement, expected='raise_exception'):
        sql = "DO $$ BEGIN BEGIN " + statement + "; RAISE EXCEPTION USING ERRCODE='XX001',MESSAGE='unexpected permission'; EXCEPTION WHEN " + expected + " THEN NULL; END; END $$;\n"
        self.run_sql(sql)

    def test_durable_claim_cannot_replay_or_change_event_or_deadline(self):
        self.create(); self.insert()
        self.reject("UPDATE nexus_private_calendar_probe_v1.runs SET event_id=repeat('c',64)")
        self.reject("UPDATE nexus_private_calendar_probe_v1.runs SET closes_at=closes_at+interval '1 minute'")
        self.reject("UPDATE nexus_private_calendar_probe_v1.runs SET state='refreshed'")
        self.reject("DELETE FROM nexus_private_calendar_probe_v1.runs")
        self.reject("INSERT INTO nexus_private_calendar_probe_v1.runs SELECT * FROM nexus_private_calendar_probe_v1.runs", 'unique_violation')

    def test_runtime_has_no_probe_authority_or_secret_custody(self):
        self.create(); self.insert()
        self.run_sql('SET SESSION AUTHORIZATION nexus_pilot_runtime_v1;\n'
            "DO $$ BEGIN BEGIN SELECT * FROM nexus_private_calendar_probe_v1.runs; RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN insufficient_privilege THEN NULL; END; END $$;\n")

    def test_terminal_state_cannot_return_to_attempt(self):
        self.create(); self.insert()
        for state in ('response_retained','refreshed','write_claimed','unknown'):
            self.run_sql("SET SESSION AUTHORIZATION nexus_inbox_teste;\nUPDATE nexus_private_calendar_probe_v1.runs SET state='"+state+"';\n")
        self.reject("UPDATE nexus_private_calendar_probe_v1.runs SET state='write_claimed'")


if __name__ == '__main__':
    unittest.main()
