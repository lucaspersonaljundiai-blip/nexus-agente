"""Comparison/redaction boundaries; actual DDL rehearsal is recorded separately."""
from copy import deepcopy
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import inspect_change_migration_prerequisites as m
import test_integrated_pilot_schema_inspection as fixture


class CompareTests(unittest.TestCase):
    def setUp(self): self.expected=json.loads(m.EXPECTED.read_text())
    def test_exact_prechange_and_completed_phases_are_distinct(self):
        for phase,current in self.expected['snapshots'].items():
            result=m.compare_catalog(deepcopy(current),self.expected)
            self.assertEqual(result['globally_matching_phases'],[phase])
            self.assertFalse(result['migration_authorized'])
            self.assertFalse(result['operational_readiness_proven'])
            self.assertFalse(result['runtime_write_acl_verified'])
    def test_partial_state_is_not_accepted_as_complete_phase(self):
        current=deepcopy(self.expected['snapshots']['before_changes'])
        current['nexus_google_write_policy_v1.policies']=self.expected['snapshots']['after_reschedule']['nexus_google_write_policy_v1.policies']
        self.assertEqual(m.compare_catalog(current,self.expected)['globally_matching_phases'],[])
    def test_missing_prerequisite_is_named_without_raw_data(self):
        current=deepcopy(self.expected['snapshots']['before_changes'])
        name='public.nexus_family_pilot_events';current[name]=None
        result=m.compare_catalog(current,self.expected)
        self.assertFalse(result['relations'][name]['exists'])
        self.assertIn('sender_digest',result['relations'][name]['missing_prechange_columns'])
        self.assertEqual(result['globally_matching_phases'],[])
    def test_changed_constraint_and_trigger_function_break_exact_match(self):
        for section,field in [('constraints','definition'),('triggers','function_md5')]:
            current=deepcopy(self.expected['snapshots']['after_reschedule'])
            current['public.nexus_family_cancel_confirmations'][section][0][field]='private-sentinel'
            result=m.compare_catalog(current,self.expected)
            self.assertEqual(result['globally_matching_phases'],[])
            self.assertNotIn('private-sentinel',json.dumps(result))
    def test_untrusted_default_value_is_hashed_and_never_reported(self):
        current=deepcopy(self.expected['snapshots']['before_changes'])
        current['public.nexus_family_pilot_events']['columns'][0]['default']='private-sentinel'
        result=m.compare_catalog(current,self.expected)
        self.assertNotIn('private-sentinel',json.dumps(result))
        self.assertEqual(result['globally_matching_phases'],[])
    def test_wrong_source_or_incomplete_snapshot_fails_closed(self):
        for expected in (self.expected|{'source_commit':'other'}, self.expected|{'snapshots':{} }):
            with self.assertRaises(ValueError):m.compare_catalog(self.expected['snapshots']['before_changes'],expected)
        with self.assertRaises(ValueError):m.compare_catalog({},self.expected)
    def test_failed_existing_guard_cannot_query_new_catalog(self):
        con=fixture.Connection(fixture.Cursor(readonly='off'))
        self.assertEqual(m.inspect(con,expected_user='private')['status'],'NOT_VERIFIED')
        self.assertFalse(any(sql==m.CATALOG_SQL for sql,args in con.c.calls))
    def test_shared_entrypoint_returns_success_for_valid_comparison_receipt(self):
        f=fixture.InspectionTests();pg,info=f.driver({},None)
        info.conninfo_to_dict.return_value={'dbname':m.base.DATABASE,'user':'private','host':'internal'}
        pg.connect.return_value=fixture.Connection(fixture.Cursor())
        result=m.compare_catalog(self.expected['snapshots']['before_changes'],self.expected)
        out=io.StringIO()
        with patch.dict(sys.modules,{'psycopg':pg,'psycopg.conninfo':info}),\
             patch.dict(os.environ,{'RENDER_SERVICE_ID':m.base.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'private-sentinel'},clear=True),\
             patch.object(sys,'argv',['script','--inspect-existing-test-schema']),contextlib.redirect_stdout(out):
            self.assertEqual(m.base.main(inspector=lambda *args,**kwargs:result),0)
        self.assertNotIn('private-sentinel',out.getvalue())

    def test_catalog_query_and_rollback_return_only_redacted_comparison(self):
        current=self.expected['snapshots']['before_changes']
        class Cursor(fixture.Cursor):
            def execute(inner,sql,args=()):
                if sql==m.CATALOG_SQL:
                    inner.calls.append((sql,args));inner.rows=[(deepcopy(current),)]
                else:super().execute(sql,args)
        con=fixture.Connection(Cursor())
        with patch.object(m.base,'inspect',return_value={'status':'CATALOG_INSPECTED'}):
            result=m.inspect(con,expected_user='private')
        self.assertEqual(result['status'],'CHANGE_PREREQUISITES_INSPECTED')
        self.assertEqual(result['globally_matching_phases'],['before_changes'])
        con.rollback.assert_called_once_with()

    def test_second_readonly_guard_and_bad_catalog_fail_closed(self):
        con=fixture.Connection(fixture.Cursor(readonly='off'))
        with patch.object(m.base,'inspect',return_value={'status':'CATALOG_INSPECTED'}):
            result=m.inspect(con,expected_user='private')
        self.assertEqual(result['status'],'NOT_VERIFIED')
        self.assertFalse(any(sql==m.CATALOG_SQL for sql,args in con.c.calls))
        con.rollback.assert_called_once_with()

    def test_pg18_redundant_notnull_is_distinguished_from_raw_change(self):
        current=deepcopy(self.expected['snapshots']['before_changes'])
        rel='public.nexus_family_pilot_events'
        name=next(c['name'] for c in current[rel]['columns'] if c['notnull'])
        current[rel]['constraints'].append(dict(name='synthetic_not_null',type='n',
            validated=True,enforced=True,columns=[name],deferred=False,deferrable=False,definition='NOT NULL '+name))
        result=m.compare_catalog(current,self.expected)
        self.assertEqual(result['globally_matching_phases'],[])
        self.assertEqual(result['globally_logical_matching_phases'],['before_changes'])
        self.assertFalse(result['migration_authorized'])
        for field in ('validated','enforced'):
            bad=deepcopy(current);bad[rel]['constraints'][-1][field]=False
            self.assertEqual(m.compare_catalog(bad,self.expected)['globally_logical_matching_phases'],[])
        bad=deepcopy(current)
        next(c for c in bad[rel]['columns'] if c['name']==name)['notnull']=False
        self.assertEqual(m.compare_catalog(bad,self.expected)['globally_logical_matching_phases'],[])


if __name__=='__main__':unittest.main()
