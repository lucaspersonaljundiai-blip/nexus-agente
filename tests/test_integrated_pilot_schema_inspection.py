"""Metadata-only boundaries. Scripted DBAPI, no live database/provider claim."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

PATH = Path(__file__).resolve().parents[1] / 'scripts/inspect_integrated_pilot_schema.py'
SPEC = importlib.util.spec_from_file_location('integrated_schema', PATH)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


class Cursor:
    def __init__(self, *, readonly='on', target=(True, True), role=True, absent=(), bad=None):
        self.readonly, self.target, self.role = readonly, target, role
        self.absent, self.bad = absent, bad
        self.calls = []; self.rows = []
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, sql, args=()):
        self.calls.append((sql,args))
        if sql == 'SHOW transaction_read_only': self.rows = [(self.readonly,)]
        elif sql.startswith('SELECT current_database()'): self.rows = [self.target]
        elif sql.startswith('SELECT EXISTS('): self.rows = [(self.role,)]
        elif sql == m.RELATION_SQL:
            relation = '.'.join(args[-2:])
            self.rows = [] if relation in self.absent else [self.bad if self.bad is not None else (True,False,True,False,False,False)]
        else: raise AssertionError('Unexpected SQL')
    def fetchone(self): return self.rows.pop(0) if self.rows else None


class Connection:
    def __init__(self, cursor): self.c = cursor; self.rollback = Mock()
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def cursor(self): return self.c


class InspectionTests(unittest.TestCase):
    def test_catalog_only_preserves_column_acl_distinction_and_rolls_back(self):
        cur=Cursor();con=Connection(cur)
        result=m.inspect(con,expected_user='private')
        self.assertEqual(result['status'],'CATALOG_INSPECTED')
        self.assertFalse(result['operational_readiness_proven'])
        self.assertFalse(result['application_rows_read'])
        self.assertFalse(result['policy_validity_verified'])
        self.assertEqual(len(result['relations']),len(m.RELATIONS))
        for sql,args in cur.calls:
            self.assertIn(sql.split()[0],('SELECT','SHOW'))
            if sql==m.RELATION_SQL:
                self.assertEqual(args[:6],(m.RUNTIME_ROLE,)*6)
                self.assertIn('FROM pg_catalog.pg_class',sql)
                self.assertNotIn('ciphertext',sql)
        acl=result['relations'][m.RELATIONS[0]]
        self.assertFalse(acl['full_table_select']);self.assertTrue(acl['any_column_select'])
        con.rollback.assert_called_once_with()

    def test_missing_relations_are_reported_without_querying_them(self):
        cur=Cursor(absent=m.RELATIONS);con=Connection(cur)
        result=m.inspect(con,expected_user='private')
        self.assertEqual(result['status'],'CATALOG_INSPECTED')
        self.assertTrue(all(v=={'exists':False} for v in result['relations'].values()))
        self.assertFalse(result['operational_readiness_proven'])

    def test_writable_or_wrong_target_or_missing_role_stops_before_catalog(self):
        for cur in (Cursor(readonly='off'),Cursor(target=(False,True)),
                    Cursor(target=(True,False)),Cursor(role=False)):
            con=Connection(cur);result=m.inspect(con,expected_user='private')
            self.assertEqual(result['status'],'NOT_VERIFIED')
            self.assertNotIn('relations',result)
            self.assertFalse(any(sql==m.RELATION_SQL for sql,args in cur.calls))
            con.rollback.assert_called_once_with()

    def test_malformed_metadata_and_rollback_failure_cannot_report_success(self):
        for bad in ((1,)*6,(True,)*5,('private-secret',)*6):
            result=m.inspect(Connection(Cursor(bad=bad)),expected_user='private')
            self.assertEqual(result['status'],'NOT_VERIFIED')
            self.assertNotIn('private-secret',json.dumps(result))
        con=Connection(Cursor());con.rollback.side_effect=RuntimeError('private-secret')
        result=m.inspect(con,expected_user='private')
        self.assertEqual(result['stage'],'rollback');self.assertNotIn('relations',result)

    def test_wrong_service_or_missing_explicit_mode_never_connects(self):
        for service,args in (('other',['script','--inspect-existing-test-schema']),
                              (m.SERVICE,['script'])):
            env={'RENDER_SERVICE_ID':service,'PILOT_DATABASE_ADMIN_DSN':'private-secret'}
            out=io.StringIO()
            with patch.dict(os.environ,env,clear=True),patch.object(sys,'argv',args),contextlib.redirect_stdout(out):
                self.assertEqual(m.main(),1)
                self.assertEqual(os.environ['PILOT_DATABASE_ADMIN_DSN'],'private-secret')
            self.assertNotIn('private-secret',out.getvalue())

    def driver(self, config, con):
        pg=types.ModuleType('psycopg');pg.connect=Mock(return_value=con)
        info=types.ModuleType('psycopg.conninfo');info.conninfo_to_dict=Mock(return_value=config)
        return pg,info

    def test_main_enforces_readonly_tls_scram_and_strips_unused_keys(self):
        con=Connection(Cursor());pg,info=self.driver({'dbname':m.DATABASE,'user':'private','host':'internal'},con)
        env={'RENDER_SERVICE_ID':m.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'private-secret',
             'PILOT_BROWSER_ENCRYPTION_KEY_B64':'unused-secret'}
        out=io.StringIO()
        with patch.dict(sys.modules,{'psycopg':pg,'psycopg.conninfo':info}),patch.dict(os.environ,env,clear=True),\
             patch.object(sys,'argv',['script','--inspect-existing-test-schema']),contextlib.redirect_stdout(out):
            self.assertEqual(m.main(),0)
            self.assertNotIn('PILOT_DATABASE_ADMIN_DSN',os.environ)
            self.assertNotIn('PILOT_BROWSER_ENCRYPTION_KEY_B64',os.environ)
        options=pg.connect.call_args.kwargs
        self.assertEqual(options['sslmode'],'require');self.assertEqual(options['require_auth'],'scram-sha-256')
        self.assertFalse(options['autocommit']);self.assertIn('default_transaction_read_only=on',options['options'])
        self.assertNotIn('private-secret',out.getvalue());self.assertNotIn('unused-secret',out.getvalue())

    def test_other_database_or_service_override_never_opens_connection(self):
        for update in ({'dbname':'production'},{'service':'other'},{'hostaddr':'203.0.113.1'},{'host':'a,b'}):
            pg,info=self.driver({'dbname':m.DATABASE,'user':'private','host':'internal'}|update,Connection(Cursor()))
            out=io.StringIO()
            with patch.dict(sys.modules,{'psycopg':pg,'psycopg.conninfo':info}),\
                 patch.dict(os.environ,{'RENDER_SERVICE_ID':m.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'private-secret'},clear=True),\
                 patch.object(sys,'argv',['script','--inspect-existing-test-schema']),contextlib.redirect_stdout(out):
                self.assertEqual(m.main(),1)
            pg.connect.assert_not_called();self.assertNotIn('private-secret',out.getvalue())

    def test_driver_exception_never_prints_connection_details(self):
        pg,info=self.driver({'dbname':m.DATABASE,'user':'private','host':'internal'},Connection(Cursor()))
        pg.connect.side_effect=RuntimeError('private-secret')
        out=io.StringIO()
        with patch.dict(sys.modules,{'psycopg':pg,'psycopg.conninfo':info}),\
             patch.dict(os.environ,{'RENDER_SERVICE_ID':m.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'private-secret'},clear=True),\
             patch.object(sys,'argv',['script','--inspect-existing-test-schema']),contextlib.redirect_stdout(out):
            self.assertEqual(m.main(),1)
        self.assertNotIn('private-secret',out.getvalue())


if __name__=='__main__':unittest.main()
