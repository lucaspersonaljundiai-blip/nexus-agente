"""Read-only diagnosis after a refused rehearsal. No DDL, grants, rows or retries."""
import json
import os
import sys
import re
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))

SERVICE='srv-dbqjc0ec6qcc73fh2mag'
DATABASE='nexus_whatsapp_inbox_teste'
OWNER='nexus_inbox_teste'
ROLE='nexus_pilot_runtime_v1'

def main():
    stage='inputs'
    result={'status':'NOT_VERIFIED','read_only':True,'provider_called':False,'rehearsal_retried':False}
    try:
        if sys.argv[1:]!=['--inspect-rehearsal-preconditions-only'] or os.environ.get('RENDER_SERVICE_ID')!=SERVICE:raise PermissionError()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if cfg.get('dbname')!=DATABASE or cfg.get('user')!=OWNER or cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or cfg.get('service') or cfg.get('hostaddr'):raise PermissionError()
        stage='read_only_connection'
        with psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,options='-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000') as con:
            with con.cursor() as cur:
                checks={}
                queries={
                  'expected_database_and_identity':("SELECT current_database()=%s AND current_user=%s AND session_user=current_user",(DATABASE,OWNER)),
                  'postgres18':("SELECT current_setting('server_version_num')::int BETWEEN 180000 AND 189999",None),
                  'tls':("SELECT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)",None),
                  'read_only':("SELECT current_setting('transaction_read_only')='on'",None),
                  'private_owner_not_super_or_bypass':("SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname=current_user",None),
                  'runtime_role_safe':("SELECT NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole FROM pg_roles WHERE rolname=%s",(ROLE,)),
                  'runtime_not_owner_member':("SELECT NOT pg_has_role(%s,current_user,'MEMBER')",(ROLE,)),
                  'refresh_schema_owned_by_private':("SELECT nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_namespace WHERE nspname='nexus_pilot_refresh_v1'",None),
                  'runtime_no_schema_create':("SELECT NOT has_schema_privilege(%s,'nexus_pilot_refresh_v1','CREATE')",(ROLE,)),
                  'private_table_absent':("SELECT to_regclass('nexus_pilot_refresh_v1.private_approvals') IS NULL",None),
                  'claim_function_absent':("SELECT to_regprocedure('nexus_pilot_refresh_v1.keep_execution_claim()') IS NULL",None),
                  'truncate_function_absent':("SELECT to_regprocedure('nexus_pilot_refresh_v1.deny_execution_claim_truncate()') IS NULL",None),
                  'all_windows_closed':("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE opens_at<=clock_timestamp() AND closes_at>clock_timestamp())",None),
                  'all_write_flags_disabled':("SELECT COALESCE(bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE AND cancel_authorized IS FALSE AND reschedule_authorized IS FALSE),true) FROM nexus_google_write_policy_v1.policies",None),
                }
                for name,(query,args) in queries.items():
                    stage=name
                    cur.execute(query,args)
                    row=cur.fetchone()
                    checks[name]=bool(row is not None and row[0] is True)
                stage='catalog_drift_only'
                import inspect_integrated_pilot_acl as catalog
                root=Path(__file__).resolve().parents[1]
                prior=json.loads((root/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())['relations']
                source=(root/'tools/twohour_pg_validation/activation/CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql').read_text()
                relations=sorted(json.loads(re.search(r'\$final_acl\$(.*?)\$final_acl\$',source,re.S).group(1)))
                differences={}
                maintain=[]
                for relation in relations:
                    schema,table=relation.split('.')
                    cur.execute(catalog.table_query(),(ROLE,)*5+(schema,table))
                    row=cur.fetchone()
                    actual=row[0] if row else None
                    if actual!=prior[relation]:
                        differences[relation]=[k for k in set(actual or {})|set(prior[relation] or {}) if (actual or {}).get(k)!=(prior[relation] or {}).get(k)]
                    cur.execute('SELECT has_table_privilege(%s,%s,\'MAINTAIN\')',(ROLE,relation))
                    if cur.fetchone()==(True,):maintain.append(relation)
                cur.execute("SELECT NOT EXISTS(SELECT 1 FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a WHERE d.defaclrole=current_user::regrole AND d.defaclobjtype='r' AND d.defaclnamespace IN (0,'nexus_pilot_refresh_v1'::regnamespace) AND (a.grantee=0 OR CASE WHEN a.grantee<>0 THEN pg_has_role(%s,a.grantee,'USAGE') ELSE false END))",(ROLE,))
                default_safe=cur.fetchone()==(True,)
                result.update(catalog_drift=differences,runtime_maintain_relations=maintain,private_default_acl_safe=default_safe)
                result.update(status='READ_ONLY_PRECONDITIONS_INSPECTED',checks=checks,known_false_checks=[name for name,value in checks.items() if not value])
            con.rollback()
    except Exception as error:
        result.update(stage=stage,error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None))
    print('CONNECTED_REHEARSAL_PREFLIGHT '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='READ_ONLY_PRECONDITIONS_INSPECTED' else 1

if __name__=='__main__':raise SystemExit(main())
