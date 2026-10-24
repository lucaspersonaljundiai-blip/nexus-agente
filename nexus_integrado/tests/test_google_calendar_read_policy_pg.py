"""Synthetic policy records, AES-GCM and minimal DBAPI fake; no PG/network."""
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest
from nexus_adaptacao.google_calendar_read_policy_pg import (
    PostgresCalendarReadPolicyRepository, CalendarReadPolicyRejected, SCHEMA_SQL)
from test_google_oauth_pg_storage import FixtureKeys
from test_google_oauth_backend_http import NOW


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Network forbidden')).start()
        self.ctx = OperatorContext('s'*48, 'operator', 'clinic', 'calendar@example.invalid',
            'synthetic-subject', 'c'*48, NOW+timedelta(hours=1))
        self.now = NOW
        self.cipher = EnvelopeCipher(FixtureKeys())
        self.data = dict(operator_id=self.ctx.operator_id, clinic_id=self.ctx.clinic_id,
            calendar_id=self.ctx.calendar_id, google_account=self.ctx.expected_google_account,
            professional_id='professional', unit_id='unit', calendar_timezone='America/Sao_Paulo')
        self.locator = _digest(b'i'*32, 'calendar-read-policy-binding', list(self.data.values())[:4])
        self.calls = []
        self.row = None
        self.fail = False
        self.connection = None
        owner = self
        class Connection:
            autocommit = False
            def cursor(self): return self
            def execute(self, sql, params):
                owner.calls.append((sql,params))
                self.match = params == (owner.locator,)
                if owner.fail: raise RuntimeError('synthetic-sensitive-error')
            def fetchone(self): return owner.row if self.match else None
            def commit(self): pass
            def rollback(self): pass
            def close(self): pass
        def connect():
            self.connection = Connection()
            return self.connection
        self.repo = PostgresCalendarReadPolicyRepository(connect,self.cipher,
            index_key=b'i'*32,clock=lambda:self.now)
        self.seal()

    def seal(self):
        self.row = (1,NOW+timedelta(minutes=30),True,True,False,False,
            *self.cipher.seal('calendar-read-policy',self.locator,json.dumps(self.data).encode()),NOW)

    def load(self): return self.repo.load_read_policy(self.ctx)

    def denied(self):
        with self.assertRaisesRegex(CalendarReadPolicyRejected,
                '^Current Calendar read policy unavailable$') as raised:
            self.load()
        self.assertTrue(raised.exception.__suppress_context__)

    def test_valid_current_record_only_select_and_no_constructor_io(self):
        self.assertEqual([],self.calls)
        record=self.load()
        self.assertTrue(record.read_authorized and record.clinic_consented)
        self.assertEqual('1',record.permission_version)
        self.assertEqual('professional',record.scope.professional_id)
        self.assertNotIn(self.ctx.expected_google_account,repr(record))
        self.assertTrue(all(sql.startswith('SELECT ') for sql,_ in self.calls))

    def test_denial_flags_are_independent_never_inferred_from_link(self):
        for index,value in ((2,False),(3,False),(4,True),(5,True)):
            self.seal(); row=list(self.row);row[index]=value;self.row=tuple(row)
            policy=self.load()
            self.assertFalse(policy.read_authorized and policy.clinic_consented
                             and not policy.paused and not policy.revoked)

    def test_absent_foreign_and_untyped_context_denied(self):
        original=self.ctx
        for key in ('operator_id','clinic_id','calendar_id','expected_google_account'):
            self.ctx=replace(original,**{key:'foreign'});self.denied()
        self.ctx={};self.denied()
        self.ctx=original;self.row=None;self.denied()

    def test_tampering_binding_schema_and_zone_denied(self):
        original=dict(self.data)
        for changes in ({'google_account':'foreign'},{'extra':True},
                        {'professional_id':''},{'calendar_timezone':'Invalid/Zone'}):
            self.data=original|changes;self.seal();self.denied()
        self.data=original;self.seal()
        row=list(self.row);row[8]=b'tampered';self.row=tuple(row);self.denied()

    def test_revision_and_time_rechecked_without_cache(self):
        first=self.load()
        row=list(self.row);row[0]=2;self.row=tuple(row)
        self.assertNotEqual(first,self.load())
        self.now=self.row[1];self.denied()
        times=iter([NOW,NOW-timedelta(seconds=1)])
        self.repo._clock=lambda:next(times);self.denied()

    def test_invalid_revision_flags_dbexpiry_and_driver_failures(self):
        for index,value in ((0,True),(0,0),(0,'1'),(2,1),(1,NOW),(9,NOW+timedelta(hours=2))):
            self.seal();row=list(self.row);row[index]=value;self.row=tuple(row);self.denied()
        self.seal();self.fail=True;self.denied()

    def test_spec_is_deny_by_default_and_revision_on_every_update(self):
        self.assertIn('read_authorized BOOLEAN NOT NULL DEFAULT FALSE',SCHEMA_SQL)
        self.assertIn('clinic_consented BOOLEAN NOT NULL DEFAULT FALSE',SCHEMA_SQL)
        self.assertIn('BEFORE INSERT OR UPDATE',SCHEMA_SQL)
        self.assertIn('NO CYCLE',SCHEMA_SQL)
        self.assertNotIn('google_link_authorized',SCHEMA_SQL)


if __name__=='__main__': unittest.main()
