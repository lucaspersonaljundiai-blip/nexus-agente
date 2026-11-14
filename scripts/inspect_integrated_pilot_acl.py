"""Metadata-only effective ACL/RLS audit. Never executes the review grant SQL.

Historical privileges are reference only. Reviewed grant recipes target the
old DB and need separately approved clinic/run/group bindings before adaptation.
"""
import hashlib
import json
from pathlib import Path
import re

import inspect_integrated_pilot_schema as base

ROOT=Path(__file__).resolve().parents[1]
ROLE='nexus_pilot_runtime_v1'
FILES={
 'tools/twohour_pg_validation/activation/ACL_RLS_REVIEW_ONLY.sql':'60be898957d8532e92e21a9163caecbb7f18b70b33c1c5025a603284b2b1978a',
 'tools/twohour_pg_validation/activation/REPLY_REFS_ACL_REVIEW_ONLY.sql':'3c3524526e4db1aa4a380a5b92a973caf104cfe5cd6797eaee66117bc88910d9',
 'tools/twohour_pg_validation/activation/BASELINE_ACL_FIXTURE.json':'2f6c4a034b8f57d67948d717cf807b10010c10e641838bdc1a3e8cabbb2e2bf7',
}
OPS=('SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER')
COL_OPS=('SELECT','INSERT','UPDATE','REFERENCES')
EXTRA=(
 'public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences',
 'nexus_pilot_refresh_v1.operations','nexus_pilot_refresh_v1.private_approvals',
 'nexus_private_calendar_probe_v1.runs','nexus_google_write_policy_v1.policies',
 'nexus_operator_pilot_scope_v1.scopes','nexus_approved_service_config_v1.heads',
 'nexus_approved_service_config_v1.revisions',
)


def requirements():
    sources={}
    for path,digest in FILES.items():
        data=(ROOT/path).read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Pinned source mismatch')
        sources[path]=data.decode()
    reviewed=[]
    for path,text in sources.items():
        if not path.endswith('.sql'):continue
        for match in re.finditer(r'^GRANT[ \t]+(.*?)\s+ON\s+(SCHEMA\s+)?([a-zA-Z0-9_.]+)\s+TO\s+nexus_pilot_runtime_v1;',text,re.M|re.S):
            operations,schema,target=match.groups()
            for operation in re.finditer(r'(SELECT|INSERT|UPDATE|DELETE|TRUNCATE|REFERENCES|TRIGGER|USAGE)\s*(?:\(([^)]*)\))?',operations):
                op,columns=operation.groups()
                for column in columns.split(',') if columns is not None else [None]:
                    reviewed.append(dict(kind='schema' if schema else 'relation',target=target,
                                         operation=op,column=column.strip() if column else None))
    historical=json.loads(next(v for k,v in sources.items() if k.endswith('.json')))
    return reviewed,historical


def covered(item,inventory):
    if item['kind']=='schema':
        rows=[v for k,v in inventory.items() if k.split('.')[0]==item['target'] and v is not None]
        return bool(rows) and all(v['schema_usage'] for v in rows)
    row=inventory.get(item['target'])
    if row is None:return False
    op=item['operation'];column=item['column']
    if row['table'].get(op) is True:return True
    if column is not None:return row['columns'].get(column,{}).get(op) is True
    # Column grants covering every column are effective table-wide DML/read.
    return op in COL_OPS and bool(row['columns']) and all(c.get(op) is True for c in row['columns'].values())


def summary(inventory,reviewed,historical,role):
    historical_items=[]
    for target,ops in historical['table'].items():
        for op in ops:historical_items.append(dict(kind='relation',target=target,operation=op,column=None))
    for target,ops in historical['column'].items():
        table,column=target.rsplit('.',1)
        for op in ops:historical_items.append(dict(kind='relation',target=table,operation=op,column=column))
    missing=[item for item in reviewed if not covered(item,inventory)]
    old_missing=[item for item in historical_items if not covered(item,inventory)]
    private={}
    for name in ('nexus_pilot_refresh_v1.private_approvals','nexus_private_calendar_probe_v1.runs'):
        row=inventory.get(name)
        private[name]=dict(exists=row is not None,runtime_access_denied=row is not None and not (
            any(row['table'].values()) or any(any(c.values()) for c in row['columns'].values())))
    return dict(status='CATALOG_INSPECTED',audit='RUNTIME_EFFECTIVE_ACL_RLS',role=role,
        relations=inventory,missing_reviewed_grants=missing,
        private_journal_isolation=private,
        missing_historical_reference_grants=old_missing,
        reviewed_source_database_matches_current=False,
        reviewed_scope_binding_verified=False,bindings_verified=False,
        runtime_ready=False,grants_applied=False,database_written=False,
        provider_called=False,application_rows_read=False)


def table_query():
    table=','.join("'%s',pg_catalog.has_table_privilege('%s',c.oid,'%s')"%(op,ROLE,op) for op in OPS)
    columns=','.join("'%s',pg_catalog.has_column_privilege('%s',c.oid,a.attnum,'%s')"%(op,ROLE,op) for op in COL_OPS)
    return """SELECT jsonb_build_object(
 'schema_usage',pg_catalog.has_schema_privilege(%s,n.oid,'USAGE'),
 'schema_create',pg_catalog.has_schema_privilege(%s,n.oid,'CREATE'),
 'owner_is_private_principal',c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
 'owner_is_runtime',c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=%s),
 'runtime_member_of_owner',pg_catalog.pg_has_role('nexus_pilot_runtime_v1',c.relowner,'MEMBER'),
 'rls_enabled',c.relrowsecurity,'rls_forced',c.relforcerowsecurity,
 'table',jsonb_build_object("""+table+"""),
 'grant_option',pg_catalog.has_table_privilege(%s,c.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,DELETE WITH GRANT OPTION,TRUNCATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION,TRIGGER WITH GRANT OPTION')
 OR pg_catalog.has_any_column_privilege(%s,c.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION'),
 'columns',COALESCE((SELECT jsonb_object_agg(a.attname,jsonb_build_object("""+columns+"""))
 FROM pg_catalog.pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped),'{}'::jsonb),
 'policies',COALESCE((SELECT jsonb_agg(jsonb_build_object('name',p.polname,'command',p.polcmd,
   'permissive',p.polpermissive,'using_md5',pg_catalog.md5(pg_catalog.pg_get_expr(p.polqual,p.polrelid)),
   'check_md5',pg_catalog.md5(pg_catalog.pg_get_expr(p.polwithcheck,p.polrelid))) ORDER BY p.polname)
 FROM pg_catalog.pg_policy p WHERE p.polrelid=c.oid),'[]'::jsonb))
 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname=%s AND c.relname=%s AND c.relkind IN ('r','p')"""


def inspect(connection,*,expected_user):
    checked=base.inspect(connection,expected_user=expected_user)
    if checked['status']!='CATALOG_INSPECTED':return checked
    stage='sources';result=dict(status='NOT_VERIFIED',database_written=False,provider_called=False)
    try:
        reviewed,historical=requirements()
        relations=set(historical['table'])|set(EXTRA)
        relations|={item['target'] for item in reviewed if item['kind']=='relation'}
        with connection.cursor() as cur:
            cur.execute('SHOW transaction_read_only')
            if cur.fetchone()!=('on',):raise ValueError()
            stage='runtime_role'
            cur.execute("SELECT rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,rolreplication,rolcanlogin,"
                "pg_catalog.pg_has_role(%s,current_user,'MEMBER'),"
                "EXISTS(SELECT 1 FROM pg_catalog.pg_roles p WHERE (p.rolsuper OR p.rolbypassrls) AND pg_catalog.pg_has_role(%s,p.oid,'MEMBER')) "
                "FROM pg_catalog.pg_roles WHERE rolname=%s",(ROLE,ROLE,ROLE))
            row=cur.fetchone()
            if type(row) is not tuple or len(row)!=8 or any(type(v) is not bool for v in row):raise ValueError()
            role=dict(zip(('superuser','bypass_rls','create_database','create_role','replication','login',
                           'member_of_private_principal','member_of_any_superuser_or_bypass_role'),row))
            stage='effective_privileges';inventory={};query=table_query()
            for name in sorted(relations):
                schema,table=name.split('.')
                cur.execute(query,(ROLE,)*5+(schema,table))
                row=cur.fetchone()
                if row is None:inventory[name]=None
                elif len(row)==1 and type(row[0]) is dict and cur.fetchone() is None:inventory[name]=row[0]
                else:raise ValueError()
            result=summary(inventory,reviewed,historical,role)
    except Exception:result['stage']=stage
    finally:
        try:connection.rollback()
        except Exception:result=dict(status='NOT_VERIFIED',stage='rollback',database_written=False,provider_called=False)
    return result


def grouped(items):
    result={}
    for item in items:
        group=result.setdefault(item['target'],{})
        group.setdefault(item['operation'],[]).append(item['column'] or '*')
    return result


def inspect_and_report(connection,*,expected_user):
    result=inspect(connection,expected_user=expected_user)
    if result.get('audit')!='RUNTIME_EFFECTIVE_ACL_RLS':return result
    # Per-relation lines avoid truncating a large metadata receipt. No data rows
    # or raw policy expressions are ever emitted.
    relations=result.pop('relations')
    for name,metadata in relations.items():
        print('INTEGRATED_PILOT_ACL_RELATION '+json.dumps(dict(relation=name,metadata=metadata),sort_keys=True),flush=True)
    result['relations_inspected']=len(relations)
    for key in ('missing_reviewed_grants','missing_historical_reference_grants'):
        items=result.pop(key)
        result[key+'_count']=len(items)
        result[key+'_by_target']=grouped(items)
    return result


if __name__=='__main__':raise SystemExit(base.main(inspector=inspect_and_report))
