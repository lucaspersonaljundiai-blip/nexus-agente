"""Read-only collection, effective-column grants, source and isolation checks."""
from copy import deepcopy
from pathlib import Path
import sys
import io
import contextlib
import json
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import inspect_integrated_pilot_acl as m


def row():
    return dict(schema_usage=True,schema_create=False,owner_is_private_principal=True,
        owner_is_runtime=False,runtime_member_of_owner=False,rls_enabled=False,rls_forced=False,
        table={op:False for op in m.OPS},grant_option=False,
        columns={'a':{op:True for op in m.COL_OPS},'b':{op:True for op in m.COL_OPS}},policies=[])


class Collector:
    def __init__(self,readonly=True,malformed=False):
        self.readonly=readonly;self.malformed=malformed;self.rows=[];self.calls=[]
        self.rollback=Mock()
    def cursor(self):return self
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def execute(self,sql,args=()):
        self.calls.append((sql,args));self.rows=[]
        if sql=='SHOW transaction_read_only':self.rows=[('on' if self.readonly else 'off',)]
        elif sql.startswith('SELECT rolsuper'):self.rows=[(False,False,False,False,False,True,False,False)]
        elif sql==m.table_query():
            self.assert_params=args
            self.rows=[('private-sentinel',)] if self.malformed else [(row(),)]
        else:raise AssertionError('Unexpected statement')
    def fetchone(self):return self.rows.pop(0) if self.rows else None


class AuditTests(unittest.TestCase):
    def test_all_column_grants_satisfy_effective_select_without_table_grant(self):
        inv={'public.test':row()}
        for op in ('SELECT','INSERT','UPDATE'):
            self.assertTrue(m.covered(dict(kind='relation',target='public.test',operation=op,column=None),inv))
        inv['public.test']['columns']['b']['SELECT']=False
        self.assertFalse(m.covered(dict(kind='relation',target='public.test',operation='SELECT',column=None),inv))
    def test_one_column_grant_does_not_imply_all_columns_or_delete(self):
        inv={'public.test':row()};inv['public.test']['columns']['b']['INSERT']=False
        self.assertTrue(m.covered(dict(kind='relation',target='public.test',operation='INSERT',column='a'),inv))
        self.assertFalse(m.covered(dict(kind='relation',target='public.test',operation='INSERT',column='b'),inv))
        self.assertFalse(m.covered(dict(kind='relation',target='public.test',operation='DELETE',column=None),inv))
    def test_exact_pinned_recipes_are_parsed_as_data_only(self):
        reviewed,historical=m.requirements()
        self.assertEqual(len(reviewed),105);self.assertEqual(len(historical['table']),24)
        self.assertTrue(any(x['target']=='public.nexus_family_cancel_confirmations' for x in reviewed))
        path=next(iter(m.FILES))
        with patch.dict(m.FILES,{path:'0'*64}):
            with self.assertRaises(ValueError):m.requirements()
    def test_no_inventory_is_ever_promoted_to_runtime_readiness(self):
        reviewed,historical=m.requirements()
        result=m.summary({},reviewed,historical,{'superuser':False})
        self.assertFalse(result['runtime_ready']);self.assertFalse(result['grants_applied'])
        self.assertFalse(result['reviewed_source_database_matches_current'])
        self.assertEqual(len(result['missing_reviewed_grants']),105)
        self.assertFalse(result['private_journal_isolation']['nexus_pilot_refresh_v1.private_approvals']['runtime_access_denied'])
    def test_private_isolation_requires_presence_and_no_effective_column_access(self):
        r=row();r['columns']={};inv={'nexus_pilot_refresh_v1.private_approvals':r}
        result=m.summary(inv,[],{'table':{},'column':{}},{})
        self.assertTrue(result['private_journal_isolation']['nexus_pilot_refresh_v1.private_approvals']['runtime_access_denied'])
        r['columns']['secret']={op:op=='SELECT' for op in m.COL_OPS}
        self.assertFalse(m.summary(inv,[],{'table':{},'column':{}},{})['private_journal_isolation']['nexus_pilot_refresh_v1.private_approvals']['runtime_access_denied'])
    def test_existing_guard_failure_prevents_new_catalog_reads(self):
        con=Collector()
        with patch.object(m.base,'inspect',return_value={'status':'NOT_VERIFIED'}):
            self.assertEqual(m.inspect(con,expected_user='private')['status'],'NOT_VERIFIED')
        self.assertEqual(con.calls,[])
    def test_all_executed_statements_are_select_or_show_and_rollback_occurs(self):
        con=Collector()
        with patch.object(m.base,'inspect',return_value={'status':'CATALOG_INSPECTED'}):
            result=m.inspect(con,expected_user='private')
        self.assertEqual(result['status'],'CATALOG_INSPECTED')
        self.assertFalse(result['runtime_ready']);con.rollback.assert_called_once_with()
        self.assertTrue(all(q.lstrip().split()[0] in ('SELECT','SHOW') for q,a in con.calls))
        self.assertEqual(con.assert_params[:5],(m.ROLE,)*5)
    def test_readonly_and_malformed_metadata_fail_closed_without_secret_text(self):
        for con in (Collector(readonly=False),Collector(malformed=True)):
            with patch.object(m.base,'inspect',return_value={'status':'CATALOG_INSPECTED'}):
                result=m.inspect(con,expected_user='private')
            self.assertEqual(result['status'],'NOT_VERIFIED')
            self.assertNotIn('private-sentinel',str(result));con.rollback.assert_called_once_with()

    def test_receipts_are_split_without_losing_relation_or_missing_grants(self):
        reviewed,historical=m.requirements();result=m.summary({'public.test':row()},reviewed,historical,{})
        output=io.StringIO()
        with patch.object(m,'inspect',return_value=result),contextlib.redirect_stdout(output):
            receipt=m.inspect_and_report(None,expected_user='private')
        self.assertEqual(receipt['relations_inspected'],1)
        self.assertEqual(receipt['missing_reviewed_grants_count'],105)
        self.assertNotIn('relations',receipt)
        lines=output.getvalue().splitlines();self.assertEqual(len(lines),1)
        self.assertEqual(json.loads(lines[0].split(' ',1)[1])['relation'],'public.test')


if __name__=='__main__':unittest.main()
