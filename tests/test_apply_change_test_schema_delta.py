"""Executor boundaries and uncertain COMMIT handling; no live connection."""
from copy import deepcopy
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import apply_change_test_schema_delta as m


class Cursor:
    def __init__(self,owner):self.o=owner;self.rows=[]
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def execute(self,sql,args=()):
        o=self.o;o.calls.append((sql,args));self.rows=[]
        if sql=='SHOW transaction_read_only':self.rows=[('on' if o.readonly else 'off',)]
        elif sql.startswith('SELECT current_database()'):self.rows=[o.target]
        elif sql.startswith('SELECT pg_catalog.pg_try_advisory'):self.rows=[(o.advisory,)]
        elif sql==m.LOCK_SQL:
            if o.busy:raise RuntimeError('private-secret')
        elif sql==m.CLOSED_WINDOW_SQL:self.rows=[(not o.active,)]
        elif sql==m.QUIET_POLICY_SQL:self.rows=[(o.quiet,)]
        elif sql==m.CATALOG_SQL:self.rows=[(deepcopy(o.current),)]
        elif sql==m.DISABLED_SQL:self.rows=[(o.disabled,)]
        elif sql==o.sql:
            o.ddl+=1
            if o.fail_ddl:raise RuntimeError('private-secret')
            o.current=deepcopy(o.post if not o.bad_post else o.before)
        else:raise AssertionError('Unexpected query')
    def fetchone(self):return self.rows.pop(0) if self.rows else None


class Connection:
    def __init__(self):
        self.sql,self.expected=m.load_inputs()
        self.before=m.mixed(self.expected)
        self.post=self.expected['snapshots']['after_reschedule']
        self.current=deepcopy(self.before)
        self.readonly=False;self.target=(True,True);self.advisory=True
        self.active=False;self.quiet=True;self.disabled=True;self.busy=False
        self.fail_ddl=False;self.bad_post=False;self.calls=[];self.ddl=0
        self.commit=Mock();self.rollback=Mock();self.close=Mock()
    def cursor(self):return Cursor(self)


class ExecutorTests(unittest.TestCase):
    def test_one_ddl_after_all_guards_and_before_one_commit(self):
        con=Connection();result=m.apply(con,expected_user='private')
        self.assertEqual(result['status'],'SCHEMA_DELTA_COMMITTED')
        self.assertEqual(con.ddl,1);con.commit.assert_called_once_with()
        con.rollback.assert_not_called();self.assertTrue(result['existing_change_constraints_preserved'])
        queries=[q for q,a in con.calls]
        self.assertLess(queries.index(m.LOCK_SQL),queries.index(con.sql))
        self.assertLess(queries.index(m.QUIET_POLICY_SQL),queries.index(con.sql))
    def test_wrong_database_user_or_readonly_prevents_locks_and_ddl(self):
        for changes in ({'target':(False,True)},{'target':(True,False)},{'readonly':True}):
            con=Connection();con.__dict__.update(changes)
            self.assertEqual(m.apply(con,expected_user='private')['status'],'NOT_APPLIED')
            self.assertEqual(con.ddl,0);con.commit.assert_not_called();con.rollback.assert_called_once_with()
            self.assertNotIn(m.LOCK_SQL,[q for q,a in con.calls])
    def test_active_window_enabled_create_or_busy_writer_prevents_ddl(self):
        for changes in ({'active':True},{'quiet':False},{'advisory':False},{'busy':True}):
            con=Connection();con.__dict__.update(changes)
            result=m.apply(con,expected_user='private')
            self.assertEqual(result['status'],'NOT_APPLIED');self.assertEqual(con.ddl,0)
            con.commit.assert_not_called();con.rollback.assert_called_once_with()
            self.assertNotIn('private-secret',json.dumps(result))
    def test_any_schema_drift_rejects_before_ddl(self):
        con=Connection();con.current['public.nexus_family_pilot_events']['columns'][0]['notnull']=False
        result=m.apply(con,expected_user='private')
        self.assertEqual(result['stage'],'current_schema');self.assertEqual(con.ddl,0)
    def test_ddl_failure_rolls_back_without_retry_or_exception_disclosure(self):
        con=Connection();con.fail_ddl=True
        result=m.apply(con,expected_user='private')
        self.assertEqual(result['status'],'NOT_APPLIED');self.assertEqual(con.ddl,1)
        con.rollback.assert_called_once_with();con.commit.assert_not_called()
        self.assertNotIn('private-secret',json.dumps(result));self.assertFalse(result['retry_allowed'])
    def test_postcondition_failure_prevents_commit(self):
        for changes in ({'bad_post':True},{'disabled':False}):
            con=Connection();con.__dict__.update(changes)
            self.assertEqual(m.apply(con,expected_user='private')['stage'],'postconditions')
            con.commit.assert_not_called();con.rollback.assert_called_once_with()
    def test_lost_commit_ack_is_unknown_without_second_ddl_or_rollback(self):
        con=Connection();con.commit.side_effect=OSError('private-secret')
        result=m.apply(con,expected_user='private')
        self.assertEqual(result['status'],'UNCONFIRMED_DO_NOT_RETRY')
        self.assertEqual(result['database_written'],'unknown');self.assertEqual(con.ddl,1)
        con.commit.assert_called_once_with();con.rollback.assert_not_called()
        self.assertNotIn('private-secret',json.dumps(result))
    def test_completed_schema_is_read_recognized_without_ddl(self):
        con=Connection();con.current=deepcopy(con.post)
        result=m.apply(con,expected_user='private')
        self.assertEqual(result['status'],'ALREADY_APPLIED_NO_DDL')
        self.assertEqual(con.ddl,0);con.commit.assert_not_called();con.rollback.assert_called_once_with()
    def test_verifier_requires_readonly_final_catalog_and_disabled_flags(self):
        for changes,expected in (({},'SCHEMA_DELTA_VERIFIED'),({'readonly':False},'NOT_VERIFIED'),
                ({'disabled':False},'NOT_VERIFIED'),({'target':(False,True)},'NOT_VERIFIED')):
            con=Connection();con.current=deepcopy(con.post);con.readonly=True;con.__dict__.update(changes)
            self.assertEqual(m.verify(con,expected_user='private')['status'],expected)
            self.assertEqual(con.ddl,0);con.commit.assert_not_called();con.rollback.assert_called_once_with()
    def test_verifier_rejects_original_partial_schema(self):
        con=Connection();con.readonly=True
        self.assertEqual(m.verify(con,expected_user='private')['status'],'NOT_VERIFIED')
    def test_changed_delta_or_expected_file_is_rejected(self):
        con=Connection()
        with patch.object(m,'DELTA_SHA','0'*64):
            result=m.apply(con,expected_user='private')
        self.assertEqual(result['stage'],'inputs');self.assertEqual(con.calls,[])
        with patch.object(m,'EXPECTED_SHA','0'*64):
            with self.assertRaises(ValueError):m.load_inputs()
    def test_wrong_service_or_mode_stops_before_secret_custody(self):
        for service,args in (('wrong',['script',m.APPLY]),(m.SERVICE,['script'])):
            output=io.StringIO()
            with patch.dict(os.environ,{'RENDER_SERVICE_ID':service,'PILOT_DATABASE_ADMIN_DSN':'private-secret'},clear=True),\
                 patch.object(sys,'argv',args),contextlib.redirect_stdout(output):
                self.assertEqual(m.main(),1)
                self.assertEqual(os.environ['PILOT_DATABASE_ADMIN_DSN'],'private-secret')
            self.assertNotIn('private-secret',output.getvalue())

    def test_main_uses_distinct_readonly_verification_connection_and_canonical_catalog(self):
        write=Connection();read=Connection();read.current=deepcopy(read.post);read.readonly=True
        pg=types.ModuleType('psycopg');pg.connect=Mock(side_effect=[write,read])
        info=types.ModuleType('psycopg.conninfo');info.conninfo_to_dict=Mock(return_value={
            'dbname':m.DATABASE,'user':'private','host':'internal'})
        output=io.StringIO()
        with patch.dict(sys.modules,{'psycopg':pg,'psycopg.conninfo':info}),\
             patch.dict(os.environ,{'RENDER_SERVICE_ID':m.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'private-secret',
                'PILOT_BROWSER_ENCRYPTION_KEY_B64':'unused-secret'},clear=True),\
             patch.object(sys,'argv',['script',m.APPLY]),contextlib.redirect_stdout(output):
            self.assertEqual(m.main(),0)
            self.assertNotIn('PILOT_DATABASE_ADMIN_DSN',os.environ)
            self.assertNotIn('PILOT_BROWSER_ENCRYPTION_KEY_B64',os.environ)
        self.assertEqual(pg.connect.call_count,2)
        options=[call.kwargs['options'] for call in pg.connect.call_args_list]
        self.assertIn('search_path=pg_catalog -c',options[0])
        self.assertIn('default_transaction_read_only=off',options[0])
        self.assertIn('default_transaction_read_only=on',options[1])
        for call in pg.connect.call_args_list:
            self.assertEqual(call.kwargs['sslmode'],'require')
            self.assertEqual(call.kwargs['require_auth'],'scram-sha-256')
        self.assertNotIn('private-secret',output.getvalue());self.assertNotIn('unused-secret',output.getvalue())
        write.close.assert_called_once_with();read.close.assert_called_once_with()


if __name__=='__main__':unittest.main()
