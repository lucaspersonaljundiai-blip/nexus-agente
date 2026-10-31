"""Private preparation only. No I/O at import, no human-supplied account binding."""
import sys
import json
import os
from pathlib import Path
from datetime import datetime,timedelta,timezone
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/'write_enrollment_mount_fix'/'nexus_integrado'))
sys.path.insert(0,str(ROOT/'migration_authorized'))
import migrate
import provision_read_policy as fixed
from nexus_adaptacao.google_oauth_pg_storage import _digest,_unique_object
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault,_PURPOSE
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES,_TOKEN
from nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy
from nexus_adaptacao.google_create_booking import _label
require=migrate.require
KEYS=('operator_id','clinic_id','calendar_id','google_account')
POLICY_KEYS=KEYS+('professional_id','unit_id')

def configuration(env):
    payload=fixed.payload_from_env(env)
    fields={k:payload[k] for k in POLICY_KEYS}
    dsn=env['NEXUS_META_POSTGRES_DSN'];user=migrate.validate_dsn(dsn)
    return dsn,user,fields

def dependencies(env,dsn,connect):
    from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
    from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
    deps=build_storage_dependencies(env,connect=connect,dsn=dsn)
    clock=lambda:datetime.now(timezone.utc)
    vault=PostgresWriteCredentialVault(connect,deps.cipher,index_key=deps.index_key,clock=clock)
    store=PostgresOperatorLoginStore(connect,deps.cipher,index_key=deps.index_key)
    return deps,vault,store

def binding_fields(fields):return {k:fields[k] for k in KEYS}

def principal(cur,store,fields,locking):
    subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
    cur.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s'+(' FOR SHARE' if locking else ''),(subject,))
    row=cur.fetchone();require(row is not None and row[1] is True)
    expected=dict(issuer='https://accounts.google.com',subject=fields['google_account'],operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],google_link_authorized=True)
    require(store._open('operator-principal',subject,row[2:])==expected)
    require(bytes(row[0])==store._index('clinic',[fields['clinic_id']]))

def policy(cur,deps,fields,reference,locking=False):
    locator=_digest(deps.index_key,'google-write-policy-binding-v1',[fields[k] for k in POLICY_KEYS])
    cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,paused,revoked,refresh_authorized,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s'+(' FOR SHARE' if locking else ''),(locator,))
    row=cur.fetchone();require(row is not None and len(row)==11)
    require(type(row[0]) is int and 1<=row[0]<=9223372036854775807)
    require(type(row[1]) is datetime and row[1].tzinfo is not None)
    require(all(type(x) is bool for x in row[2:8]))
    raw=deps.cipher.open('google-write-policy-v1',locator,row[8:]);require(type(raw) is bytes and len(raw)<=16384)
    data=json.loads(raw,object_pairs_hook=_unique_object)
    require(type(data) is dict and set(data)==set(POLICY_KEYS)|{'policy_ref','consent_ref','credential_ref'})
    require(all(_label(x) for x in data.values()) and len(data['policy_ref'])<=128)
    require(all(data[k]==fields[k] for k in POLICY_KEYS) and data['credential_ref']==reference.hex())
    return CurrentWritePolicy(**data,revision=row[0],valid_until=row[1],write_enrollment_authorized=row[2],clinic_write_consented=row[3],create_authorized=row[4],paused=row[5],revoked=row[6],refresh_authorized=row[7])

def authority(cur,deps,store,fields,reference,*,profile=None):
    principal(cur,store,fields,True)
    p=policy(cur,deps,fields,reference,True)
    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
    from policy_profile import expected_expiry,check_time
    if profile is not None:check_time(now,profile)
    require(p.valid_until==expected_expiry(profile) and now+timedelta(seconds=60)<p.valid_until)
    require(p.write_enrollment_authorized and p.clinic_write_consented and p.refresh_authorized)
    require(not p.create_authorized and not p.paused and not p.revoked)
    return now

def custody(cur,user,readonly=False,changes_enabled=False):
    cur.execute("SELECT current_database()=%s,current_user=%s,session_user=current_user,current_user<>%s,(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),current_setting('transaction_read_only')=%s",(migrate.DB,user,migrate.ROLE,'on' if readonly else 'off'))
    require(cur.fetchone()==(True,)*6)
    # Snapshot custody; no DDL, grants, ownership or runtime privilege changes.
    cur.execute("""SELECT c.relname,c.relowner,c.relacl::text,n.nspacl::text,
      c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
      NOT EXISTS(SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal),
      (SELECT string_agg(a.attname||':'||coalesce(a.attacl::text,''),',' ORDER BY a.attnum) FROM pg_catalog.pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped)
      FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='nexus_google_write_oauth_v1' AND c.relname IN ('credentials','credential_locks') ORDER BY c.relname""")
    rows=cur.fetchall();require(len(rows)==2 and [r[0] for r in rows]==['credential_locks','credentials'])
    require(all(r[4] is True and r[5] is True for r in rows))
    # Effective privileges must match the previously authorized column ACLs,
    # not a blanket mutation denial (enrollment/login legitimately use INSERT).
    expected={
      ('nexus_google_write_oauth_v1','credentials'): ('binding_hash','credential_ref','enrollment_hash','key_id','nonce','ciphertext'),
      ('nexus_google_write_oauth_v1','credential_locks'): ('binding_hash','owner_hash'),
      ('nexus_operator_v1','principals'): ('subject_hash','clinic_hash','active','key_id','nonce','ciphertext'),
      ('nexus_google_write_policy_v1','policies'): ('binding_hash','revision','valid_until','write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','paused','revoked','key_id','nonce','ciphertext')}
    require(type(changes_enabled) is bool)
    if changes_enabled:
        key=('nexus_google_write_policy_v1','policies')
        expected[key]+=('cancel_authorized','reschedule_authorized')
    protected=[]
    for (schema,table),columns in sorted(expected.items()):
        cur.execute("""SELECT c.relowner,c.relacl::text,n.nspacl::text,
          c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
          has_table_privilege(%s,c.oid,'INSERT,UPDATE,TRUNCATE,REFERENCES,TRIGGER'),
          has_table_privilege(%s,c.oid,'DELETE'),
          has_table_privilege(%s,c.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,DELETE WITH GRANT OPTION,TRUNCATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION,TRIGGER WITH GRANT OPTION'),
          pg_has_role(%s,c.relowner,'MEMBER'),has_schema_privilege(%s,n.oid,'CREATE'),
          has_schema_privilege(%s,n.oid,'USAGE WITH GRANT OPTION')
          FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname=%s AND c.relname=%s""",(migrate.ROLE,)*6+(schema,table))
        metadata=cur.fetchone()
        require(metadata is not None and tuple(metadata[3:])==(True,False,table=='credential_locks',False,False,False,False))
        cur.execute("""SELECT a.attname,a.attacl::text,
          has_column_privilege(%s,a.attrelid,a.attname,'SELECT'),
          has_column_privilege(%s,a.attrelid,a.attname,'INSERT'),
          has_column_privilege(%s,a.attrelid,a.attname,'UPDATE'),
          has_column_privilege(%s,a.attrelid,a.attname,'REFERENCES'),
          has_column_privilege(%s,a.attrelid,a.attname,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION')
          FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
          JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum""",(migrate.ROLE,)*5+(schema,table))
        column_rows=cur.fetchall()
        require(len(column_rows)==len(columns) and {row[0] for row in column_rows}==set(columns))
        require(all(tuple(row[2:])==(True,table!='policies',table=='principals' and row[0]=='key_id',False,False) for row in column_rows))
        # Preserve schema/table/column ACL metadata for equality across the POST.
        protected.append((schema,table,metadata,column_rows))
    return rows,protected

def connect_private(dsn,readonly=False):
    from nexus_adaptacao.google_service_scram_pg import connect_service
    return connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,options='-c search_path=pg_catalog,public -c statement_timeout=5000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=30000'+(' -c default_transaction_read_only=on' if readonly else ''))
