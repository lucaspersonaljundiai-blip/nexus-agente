"""REVIEW ONLY: new controlled packaging, not deployed. No connection or activation.
Includes reviewed empty schema + source v3 shape + ACL05 + NEW hardening06.
Requires explicit opt-in and an existing clean non-owner runtime role.
"""
from pathlib import Path
import hashlib,re
from strict_empty_migration import install_empty,prepare,UnsafeMigration

RUNTIME='nexus_pilot_runtime_v1'
# Filled at reviewed-package assembly; any edited source requires new review/hash.
HASHES={'05_create_runtime_acl_REVIEW_ONLY.sql': '8365e29571275cecf754972c21b2d507ff0e729edda5e47b730998261740eab8', '06_window_immutable_lock_REVIEW_ONLY.sql': 'ad1d0e8530cf0f72e0932a90c2d8f524e4782eb6611eb7b9b1e9c3cac8bc25c5'}

def _reviewed_sql(directory,name):
    raw=(Path(directory)/name).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=HASHES[name]:raise UnsafeMigration('Unreviewed ACL/hardening source')
    sql='\n'.join(line for line in raw.decode().splitlines() if not line.lstrip().startswith('--'))
    sql,n=re.subn(r'^\s*BEGIN;\s*$','',sql,flags=re.M)
    if n!=1:raise UnsafeMigration('Unexpected begin wrapper')
    sql,n=re.subn(r'^\s*ROLLBACK;\s*$','',sql,flags=re.M)
    if n!=1:raise UnsafeMigration('Missing review-only rollback')
    if re.search(r'^\s*(?:COMMIT|ROLLBACK)\b|^\s*BEGIN\s*;',sql,re.M):raise UnsafeMigration('Nested transaction control')
    return sql

def install_controlled(conn,directory,*,confirmed_reviewed_bundle=False,**expected):
    from psycopg.pq import TransactionStatus
    if confirmed_reviewed_bundle is not True or conn.autocommit is not True or conn.info.transaction_status != TransactionStatus.IDLE:
        raise UnsafeMigration('Explicit reviewed bundle required')
    hardening=_reviewed_sql(directory,'06_window_immutable_lock_REVIEW_ONLY.sql')
    acl=_reviewed_sql(directory,'05_create_runtime_acl_REVIEW_ONLY.sql')
    expected_columns={}
    for privilege,columns,relation in re.findall(r'GRANT\s+(SELECT|INSERT|UPDATE)\s*\(([^)]+)\)\s+ON\s+([a-z0-9_.]+)',acl+'\n'+hardening):
        for column in columns.split(','):expected_columns.setdefault(relation,{}).setdefault(column.strip(),set()).add(privilege)
    schemas,relations,functions,_=prepare(directory,include_reviewed_morpheus_v3=True)
    functions=functions|{('public','nexus_family_window_created_at_immutable_v1')}
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute('SET LOCAL search_path=pg_catalog,public')
            cur.execute("SELECT rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s",(RUNTIME,))
            if cur.fetchone()!=(False,False,False,False,False):raise UnsafeMigration('Untrusted runtime attributes')
            cur.execute("SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s",(RUNTIME,))
            if cur.fetchone():raise UnsafeMigration('Runtime has role memberships')
            cur.execute("SELECT 1 FROM pg_class c JOIN pg_roles r ON r.oid=c.relowner WHERE r.rolname=%s UNION ALL SELECT 1 FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner WHERE r.rolname=%s UNION ALL SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner WHERE r.rolname=%s",(RUNTIME,RUNTIME,RUNTIME))
            if cur.fetchone():raise UnsafeMigration('Runtime owns objects')
        # Inner transaction is a savepoint: nothing committed until outer block ends.
        result=install_empty(conn,directory,include_reviewed_morpheus_v3=True,**expected)
        with conn.cursor() as cur:
            cur.execute(hardening) # trigger and UPDATE(created_at) grant same transaction
            cur.execute(acl)
            for schema,table in [('nexus_google_write_policy_v1','policies'),('nexus_operator_pilot_scope_v1','scopes'),('nexus_approved_service_config_v1','heads'),('nexus_approved_service_config_v1','revisions'),('morpheus_changes_v1','bookings'),('morpheus_changes_v1','operations'),('morpheus_changes_v1','applied_events')]:
                relation=schema+'.'+table
                cur.execute("SELECT has_any_column_privilege(%s,%s,'INSERT'),has_any_column_privilege(%s,%s,'UPDATE'),has_table_privilege(%s,%s,'DELETE'),has_table_privilege(%s,%s,'TRUNCATE')",(RUNTIME,relation,RUNTIME,relation,RUNTIME,relation,RUNTIME,relation))
                if cur.fetchone()!=(False,False,False,False):raise UnsafeMigration('Unexpected protected mutation privilege')
            # Verify EFFECTIVE privileges, including PUBLIC/default/inherited grants.
            for schema in sorted(schemas|{'public'}):
                cur.execute("SELECT has_schema_privilege(%s,%s,'USAGE'),has_schema_privilege(%s,%s,'CREATE'),has_schema_privilege(%s,%s,'USAGE WITH GRANT OPTION'),has_schema_privilege(%s,%s,'CREATE WITH GRANT OPTION')",(RUNTIME,schema,RUNTIME,schema,RUNTIME,schema,RUNTIME,schema))
                if cur.fetchone()!=(True,False,False,False):raise UnsafeMigration('Unexpected schema authority')
            for schema,name in sorted(relations):
                relation=schema+'.'+name
                cur.execute("SELECT c.oid,c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s",(schema,name))
                oid,kind=cur.fetchone()
                if kind=='S':
                    cur.execute("SELECT has_sequence_privilege(%s,%s,'USAGE'),has_sequence_privilege(%s,%s,'SELECT'),has_sequence_privilege(%s,%s,'UPDATE')",(RUNTIME,oid,RUNTIME,oid,RUNTIME,oid))
                    if any(cur.fetchone()):raise UnsafeMigration('Unexpected sequence authority')
                    continue
                cur.execute("SELECT attname,attnum FROM pg_attribute WHERE attrelid=%s AND attnum>0 AND NOT attisdropped",(oid,))
                columns=cur.fetchall()
                for column,number in columns:
                    for privilege in ('SELECT','INSERT','UPDATE','REFERENCES'):
                        cur.execute('SELECT has_column_privilege(%s,%s,%s,%s)',(RUNTIME,oid,number,privilege))
                        allowed=cur.fetchone()[0]
                        intended=privilege in expected_columns.get(relation,{}).get(column,set())
                        if allowed != intended:raise UnsafeMigration('Effective column privilege differs from reviewed ACL')
                        cur.execute('SELECT has_column_privilege(%s,%s,%s,%s)',(RUNTIME,oid,number,privilege+' WITH GRANT OPTION'))
                        if cur.fetchone()[0]:raise UnsafeMigration('Unexpected column grant option')
                for privilege in ('DELETE','TRUNCATE','TRIGGER','MAINTAIN'):
                    cur.execute('SELECT has_table_privilege(%s,%s,%s)',(RUNTIME,oid,privilege))
                    if cur.fetchone()[0]:raise UnsafeMigration('Unexpected table authority')
                    cur.execute('SELECT has_table_privilege(%s,%s,%s)',(RUNTIME,oid,privilege+' WITH GRANT OPTION'))
                    if cur.fetchone()[0]:raise UnsafeMigration('Unexpected table grant option')
            for schema,name in sorted(functions):
                cur.execute("SELECT p.oid,p.prosecdef FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.proname=%s",(schema,name))
                rows=cur.fetchall()
                if len(rows)!=1 or rows[0][1]:raise UnsafeMigration('Unexpected privileged function')
                cur.execute("SELECT has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",(RUNTIME,rows[0][0]))
                if cur.fetchone()[0]:raise UnsafeMigration('Unexpected function grant option')
            cur.execute("SELECT tgname FROM pg_trigger WHERE tgrelid='public.nexus_family_pilot_window'::regclass AND tgname='family_window_created_at_immutable_v1' AND tgenabled='O' AND NOT tgisinternal")
            if cur.fetchone()!=('family_window_created_at_immutable_v1',):raise UnsafeMigration('Missing immutable row-lock protection')
    return {**result,'operational_acl':True,'immutable_window_lock':True,'committed':True}
