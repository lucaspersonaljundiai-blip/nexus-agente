"""Synthetic role/catalog/DBAPI responses + real AEAD; no PG/auth/ACL proof."""
from datetime import datetime,timedelta,timezone
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao import google_service_delegation_pg as m
from test_meta_authenticated_ingress_pg import Keys


class DB:
    def __init__(self,clock):
        self.clock=clock;self.calls=[];self.rows={};self.connections=0;self.role_reads=0;self.grant_reads=0
        self.principal=('service','service','scram-sha-256:service',42,'nexus',1234,'service',True,*([False]*13))
        self.role_hook=lambda:None;self.grant_hook=lambda:None;self.lose_commit=False
    def connect(self):self.connections+=1;return Connection(self)


class Connection:
    autocommit=False
    def __init__(self,db):self.db=db;self.row=None
    def cursor(self):return self
    def close(self):pass
    def rollback(self):pass
    def commit(self):
        if self.db.lose_commit:raise TimeoutError('synthetic-secret-commit')
    def fetchone(self):return self.row
    def execute(self,sql,params=()):
        self.db.calls.append((sql,params))
        if sql=='SHOW transaction_isolation':self.row=('read committed',)
        elif sql==m._PRINCIPAL_SQL:
            self.db.role_reads+=1;self.db.role_hook();self.row=self.db.principal
        elif sql=='SELECT pg_catalog.clock_timestamp()':self.row=(self.db.clock(),)
        elif sql.startswith('SELECT revision,valid_from'):
            self.db.grant_reads+=1;self.db.grant_hook();self.row=self.db.rows.get(params[0])
        else:raise AssertionError(sql)


class DelegationTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc)
        self.db=DB(lambda:self.now);self.clock=Mock(side_effect=lambda:self.now)
        self.reader=m.PostgresDatabaseServiceDelegationReader(connect=self.db.connect,cipher=EnvelopeCipher(Keys()),
            index_key=b'i'*32,clock=self.clock,enabled=True)
        self.scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id='calendar',
            google_account='subject',service_id='service',professional_id='professional',unit_id='unit',
            purpose='calendar_create',credential_ref='a'*64)
        self.binding=dict(database_oid=42,database_name='nexus',role_oid=1234,role_name='service')|self.scope
        self.locator=self.reader._store._index(m._PURPOSE,self.binding)
        self.seal();self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('No network')).start()
    def seal(self,**changes):
        data=self.binding|{'grant_ref':'protected-grant'};data.update(changes)
        envelope=self.reader._store._seal(m._PURPOSE,self.locator,data)
        self.db.rows[self.locator]=(7,self.now-timedelta(minutes=1),self.now+timedelta(minutes=5),True,False,*envelope)
    def read(self,**changes):return self.reader.read(**(self.scope|changes))
    def denied(self,**changes):
        with self.assertRaisesRegex(m.ServiceDelegationUnavailable,'^Current service delegation unavailable$') as e:self.read(**changes)
        self.assertTrue(e.exception.__suppress_context__)
    def test_actual_connection_identity_double_snapshot_no_context_or_grant_issuance(self):
        value=self.read();self.assertIs(type(value),m.CurrentDatabaseServiceDelegation)
        self.assertEqual((1234,'service','calendar_create'),(value.role_oid,value.role_name,value.purpose))
        self.assertEqual(3,self.db.role_reads);self.assertEqual(2,self.db.grant_reads)
        self.assertTrue(all(sql.startswith(('SELECT','SHOW')) for sql,_ in self.db.calls))
        self.assertFalse(hasattr(value,'csrf_token'));self.assertFalse(hasattr(value,'access_token'))
        self.assertNotIn('protected-grant',repr(value))
    def test_default_off_before_connection_or_clock(self):
        self.reader._enabled=False;self.denied()
        self.clock.assert_not_called();self.assertEqual(0,self.db.connections)
    def test_switched_original_identity_and_non_scram_denied_before_grant(self):
        original=self.db.principal
        for change in ({0:'other'}, {1:'other'}, {2:None}, {2:'trust:service'},
                       {2:'scram-sha-256:administrator'}, {2:'peer:service'}, {5:True}):
            row=list(original)
            for pos,value in change.items():row[pos]=value
            self.db.principal=tuple(row);self.denied()
        self.assertEqual(0,self.db.grant_reads)
    def test_role_privilege_membership_and_object_mutation_flags_all_fail_closed(self):
        original=self.db.principal
        for index in range(7,21):
            row=list(original);row[index]=False if index==7 else True
            self.db.principal=tuple(row);self.denied()
        self.assertEqual(0,self.db.grant_reads)
        self.assertIn('has_any_column_privilege',m._PRINCIPAL_SQL)
        self.assertIn('has_sequence_privilege',m._PRINCIPAL_SQL)
    def test_exact_scope_purpose_cipher_binding_and_missing_grant(self):
        for change in ({'clinic_id':'foreign'},{'credential_ref':'b'*64},{'purpose':'calendar_read'},
                       {'purpose':'approve_service_config'},{'sponsor_operator_id':'foreign'}):self.denied(**change)
        self.seal(role_oid=9999);self.denied()
        self.seal(extra=True);self.denied()
    def test_expired_revoked_unauthorized_and_noninteger_revision(self):
        original=self.db.rows[self.locator]
        for pos,value in ((0,True),(2,self.now),(3,False),(4,True)):
            row=list(original);row[pos]=value;self.db.rows[self.locator]=tuple(row);self.denied()
    def test_role_or_grant_revision_changes_during_blocking_reads_denied(self):
        original=self.db.principal
        def role_change():
            if self.db.role_reads==2:
                row=list(original);row[5]=9999;self.db.principal=tuple(row)
        self.db.role_hook=role_change;self.denied()
        self.db.role_hook=lambda:None;self.db.principal=original
        def grant_change():
            if self.db.grant_reads>=2:
                row=list(self.db.rows[self.locator]);row[0]+=1;self.db.rows[self.locator]=tuple(row)
        self.db.grant_hook=grant_change;self.denied()
    def test_expiry_clock_rollback_and_unknown_commit_fail_closed(self):
        def expire():
            if self.db.role_reads==3:self.now+=timedelta(minutes=5)
        self.db.role_hook=expire;self.denied()
        self.db.role_hook=lambda:None;self.seal();self.clock.side_effect=[self.now,self.now-timedelta(seconds=1)]
        self.denied()
        self.clock.side_effect=lambda:self.now;self.db.lose_commit=True;self.denied()
