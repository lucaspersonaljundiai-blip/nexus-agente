#!/usr/bin/env python3
"""Prepared exact READ-policy INSERT; requires separate explicit approval flag."""
import argparse
from datetime import datetime,timezone,timedelta
import json
import os
import re
from zoneinfo import ZoneInfo
import migrate

OPERATOR='nexus-piloto-admin'
CLINIC='nexus-piloto'
CALENDAR='8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com'
EXPIRES=datetime(2026,10,30,3,tzinfo=timezone.utc)
FIXED={'professional_id':'profissional-piloto','unit_id':'unidade-piloto','calendar_timezone':'America/Sao_Paulo'}


def payload_from_env(env):
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    rows=json.loads(env.get('NEXUS_GOOGLE_BINDINGS_JSON',''),object_pairs_hook=_unique_object)
    migrate.require(type(rows) is list and len(rows)==1 and type(rows[0]) is list and len(rows[0])==4)
    operator,clinic,calendar,subject=rows[0]
    migrate.require((operator,clinic,calendar)==(OPERATOR,CLINIC,CALENDAR))
    migrate.require(type(subject) is str and re.fullmatch('[0-9]{1,255}',subject) is not None)
    ZoneInfo(FIXED['calendar_timezone'])
    return dict(operator_id=operator,clinic_id=clinic,calendar_id=calendar,google_account=subject,**FIXED)


def check_time(now):
    migrate.require(type(now) is datetime and now.tzinfo is not None and
                    datetime(2026,10,29,tzinfo=timezone.utc)<=now<EXPIRES and EXPIRES-now<=timedelta(days=1))


def custody(cur):
    cur.execute('''SELECT n.nspacl::text,c.relacl::text,c.relowner,s.relacl::text,s.relowner,
      has_schema_privilege(%s,n.oid,'USAGE'),has_schema_privilege(%s,n.oid,'CREATE'),
      has_table_privilege(%s,c.oid,'SELECT'),has_table_privilege(%s,c.oid,'SELECT WITH GRANT OPTION'),
      has_table_privilege(%s,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
      has_any_column_privilege(%s,c.oid,'INSERT,UPDATE,REFERENCES'),
      has_sequence_privilege(%s,s.oid,'USAGE,SELECT,UPDATE'),pg_has_role(%s,c.relowner,'MEMBER'),
      c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
      EXISTS(SELECT 1 FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
        WHERE t.tgrelid=c.oid AND t.tgname='policy_revision' AND t.tgenabled='O'
        AND p.proname='bump_revision' AND p.pronamespace=n.oid AND NOT p.prosecdef)
      FROM pg_catalog.pg_namespace n JOIN pg_catalog.pg_class c ON c.relnamespace=n.oid AND c.relname='policies'
      JOIN pg_catalog.pg_class s ON s.relnamespace=n.oid AND s.relname='revision_seq'
      WHERE n.nspname='nexus_calendar_policy_v1' ''',(migrate.ROLE,)*8)
    row=cur.fetchone()
    migrate.require(row is not None and len(row)==15 and tuple(row[5:])==(True,False,True,False,False,False,False,False,True,True))
    return tuple(row[:5])


def run(conn,user,payload,dependencies,store):
    committing=False
    try:
        from nexus_adaptacao.google_oauth_pg_storage import _digest,_unique_object
        binding=[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')]
        locator=_digest(dependencies.index_key,'calendar-read-policy-binding',binding)
        subject_hash=store._index('subject',['https://accounts.google.com',payload['google_account']])
        with conn.cursor() as cur:
            cur.execute('''SELECT current_database()=%s,current_user=%s,session_user=current_user,
              current_user<>%s,(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())''',(migrate.DB,user,migrate.ROLE))
            migrate.require(cur.fetchone()==(True,)*5)
            cur.execute('SHOW transaction_read_only');migrate.require(cur.fetchone()==('off',))
            cur.execute('SELECT clock_timestamp()');check_time(cur.fetchone()[0])
            before=custody(cur)
            cur.execute('LOCK TABLE nexus_calendar_policy_v1.policies IN SHARE ROW EXCLUSIVE MODE')
            cur.execute('SELECT 1 FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s',(locator,))
            migrate.require(cur.fetchone() is None)
            cur.execute('''SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals
              WHERE subject_hash=%s FOR SHARE''',(subject_hash,))
            row=cur.fetchone();migrate.require(row is not None and row[1] is True)
            principal=store._open('operator-principal',subject_hash,row[2:])
            expected=dict(issuer='https://accounts.google.com',subject=payload['google_account'],
              operator_id=OPERATOR,clinic_id=CLINIC,calendar_id=CALENDAR,google_link_authorized=True)
            migrate.require(principal==expected and bytes(row[0])==store._index('clinic',[CLINIC]))
            raw=json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
            envelope=dependencies.cipher.seal('calendar-read-policy',locator,raw)
            cur.execute('''INSERT INTO nexus_calendar_policy_v1.policies
              (binding_hash,valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext)
              VALUES (%s,%s,TRUE,TRUE,FALSE,FALSE,%s,%s,%s) RETURNING revision''',(locator,EXPIRES,*envelope))
            revision=cur.fetchone();migrate.require(revision is not None and type(revision[0]) is int and revision[0]>0)
            cur.execute('''SELECT revision,valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext
              FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s''',(locator,))
            readback=cur.fetchone()
            migrate.require(readback is not None and tuple(readback[:6])==(revision[0],EXPIRES,True,True,False,False))
            decoded=json.loads(dependencies.cipher.open('calendar-read-policy',locator,readback[6:]),object_pairs_hook=_unique_object)
            migrate.require(decoded==payload and custody(cur)==before)
            cur.execute('SELECT clock_timestamp()');check_time(cur.fetchone()[0])
        committing=True;conn.commit();return 'COMMITTED_EXACT_READ_POLICY_ONLY'
    except Exception:
        if committing:return 'COMMIT_UNCERTAIN_DO_NOT_RETRY_VERIFY_POLICY'
        try:conn.rollback();return 'ROLLED_BACK_NO_COMMIT_ATTEMPTED'
        except Exception:return 'NO_COMMIT_ATTEMPTED_CONNECTION_FAILED_VERIFY_POLICY'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-approved-read-policy',action='store_true')
    args=parser.parse_args();conn=None
    if not args.execute_approved_read_policy:
        print('NOT_EXECUTED_EXPLICIT_APPROVAL_REQUIRED');return 1
    try:
        payload=payload_from_env(os.environ)
        dsn=os.environ.get('NEXUS_META_POSTGRES_DSN','');user=migrate.validate_dsn(dsn)
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        from nexus_adaptacao.google_service_scram_pg import connect_service
        def connect():
            return connect_service(dsn,host=migrate.HOST,port=5432,dbname=migrate.DB,user=user,
              sslmode='require',connect_timeout=5,autocommit=False,
              options='-c search_path=pg_catalog,public -c statement_timeout=10000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=15000')
        deps=build_storage_dependencies(os.environ,connect=connect,dsn=dsn)
        store=PostgresOperatorLoginStore(connect,deps.cipher,index_key=deps.index_key)
        conn=connect();status=run(conn,user,payload,deps,store)
    except Exception:status='PRECHECK_FAILED_NO_COMMIT_ATTEMPTED'
    finally:
        if conn is not None:
            try:conn.close()
            except Exception:pass
    print(status);return 0 if status=='COMMITTED_EXACT_READ_POLICY_ONLY' else 1

if __name__=='__main__':raise SystemExit(main())
