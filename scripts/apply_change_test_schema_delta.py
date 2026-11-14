"""Explicit owner-approved structural repair of the existing isolated test DB.

No credentials/providers/grants/policy activation. No arbitrary SQL or target.
An uncertain COMMIT never causes another DDL attempt; use verify mode instead.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from change_schema_catalog import CATALOG_SQL, RELATIONS, logical_catalog
from inspect_integrated_pilot_schema import DATABASE, SERVICE

ROOT=Path(__file__).resolve().parents[1]
DELTA_PATH=ROOT/'nexus_integrado/sql/change_test_schema_delta_REVIEW_ONLY.sql'
EXPECTED_PATH=ROOT/'docs/evidence/change-schema-expected-catalog-20261114.json'
DELTA_SHA='3a7e3e53d1f7b8fd810e6f66bd5f818094cef36f7198bd799a446b751adb2ee8'
EXPECTED_SHA='6f16cd5cfb5abe4c9fed2f8d0cb01856dce5c2c39eb43f8f4b084b02b3e300d9'
APPLY='--apply-owner-approved-test-schema-delta'
VERIFY='--verify-test-schema-delta-only'
LOCK_SQL='LOCK TABLE '+','.join(name for name in RELATIONS if name!='public.nexus_family_cancel_confirmations')+',public.nexus_family_pilot_window IN ACCESS EXCLUSIVE MODE NOWAIT'
QUIET_POLICY_SQL="SELECT COALESCE(bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE),TRUE) FROM nexus_google_write_policy_v1.policies"
CLOSED_WINDOW_SQL="SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE opens_at<=clock_timestamp() AND closes_at>clock_timestamp())"
DISABLED_SQL="SELECT COALESCE(bool_and(cancel_authorized IS FALSE AND reschedule_authorized IS FALSE),TRUE) FROM nexus_google_write_policy_v1.policies"


def require(value):
    if value is not True:raise ValueError('Protected migration check failed')


def load_inputs():
    delta=DELTA_PATH.read_bytes();expected=EXPECTED_PATH.read_bytes()
    require(hashlib.sha256(delta).hexdigest()==DELTA_SHA)
    require(hashlib.sha256(expected).hexdigest()==EXPECTED_SHA)
    sql=delta.decode()
    sql,n=re.subn(r'(?m)^BEGIN;[ \t]*$', '',sql);require(n==1)
    sql,n=re.subn(r'ROLLBACK;\s*$','',sql);require(n==1)
    require(re.search(r'(?m)^(?:BEGIN|COMMIT|ROLLBACK)\s*;',sql) is None)
    return sql,json.loads(expected)


def target(cur,expected_user,*,readonly):
    require(type(expected_user) is str and bool(expected_user))
    cur.execute('SHOW transaction_read_only')
    require(cur.fetchone()==('on' if readonly else 'off',))
    cur.execute('SELECT current_database()=%s,current_user=%s',(DATABASE,expected_user))
    require(cur.fetchone()==(True,True))


def catalog(cur):
    cur.execute(CATALOG_SQL);row=cur.fetchone()
    require(type(row) is tuple and len(row)==1 and type(row[0]) is dict)
    require(set(row[0])==set(RELATIONS) and cur.fetchone() is None)
    return row[0]


def matches(actual,expected):
    return all(logical_catalog(actual[name])==logical_catalog(expected[name]) for name in RELATIONS)


def mixed(expected):
    result=dict(expected['snapshots']['before_changes'])
    for name in ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations'):
        result[name]=expected['snapshots']['after_cancel'][name]
    return result


def apply(connection,*,expected_user):
    stage='inputs';commit_attempted=False
    try:
        sql,expected=load_inputs()
        with connection.cursor() as cur:
            stage='target';target(cur,expected_user,readonly=False)
            stage='exclusive_window'
            cur.execute("SELECT pg_catalog.pg_try_advisory_xact_lock(pg_catalog.hashtextextended('nexus-owner-test-schema-delta-20261114',0))")
            require(cur.fetchone()==(True,))
            cur.execute(LOCK_SQL)
            cur.execute(CLOSED_WINDOW_SQL);require(cur.fetchone()==(True,))
            cur.execute(QUIET_POLICY_SQL);require(cur.fetchone()==(True,))
            stage='current_schema';before=catalog(cur)
            if matches(before,expected['snapshots']['after_reschedule']):
                cur.execute(DISABLED_SQL);require(cur.fetchone()==(True,))
                connection.rollback()
                return dict(status='ALREADY_APPLIED_NO_DDL',database_written=False,
                            provider_called=False,retry_allowed=False)
            require(matches(before,mixed(expected)))
            stage='ddl';cur.execute(sql)
            stage='postconditions';after=catalog(cur)
            require(matches(after,expected['snapshots']['after_reschedule']))
            for name in ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations'):
                require(before[name]==after[name])
            cur.execute(DISABLED_SQL);require(cur.fetchone()==(True,))
        stage='commit';commit_attempted=True;connection.commit()
        return dict(status='SCHEMA_DELTA_COMMITTED',database_written=True,
                    provider_called=False,change_policies_enabled=False,
                    existing_change_constraints_preserved=True,retry_allowed=False)
    except Exception:
        if commit_attempted:
            return dict(status='UNCONFIRMED_DO_NOT_RETRY',stage='commit',
                        database_written='unknown',provider_called=False,retry_allowed=False)
        try:connection.rollback()
        except Exception:
            return dict(status='UNCONFIRMED_DO_NOT_RETRY',stage='rollback',
                        database_written='unknown',provider_called=False,retry_allowed=False)
        return dict(status='NOT_APPLIED',stage=stage,database_written=False,
                    provider_called=False,retry_allowed=False)


def verify(connection,*,expected_user):
    result=dict(status='NOT_VERIFIED',database_written=False,provider_called=False)
    try:
        _,expected=load_inputs()
        with connection.cursor() as cur:
            target(cur,expected_user,readonly=True)
            require(matches(catalog(cur),expected['snapshots']['after_reschedule']))
            cur.execute(DISABLED_SQL);require(cur.fetchone()==(True,))
        result=dict(status='SCHEMA_DELTA_VERIFIED',database_written=False,
                    provider_called=False,change_policies_enabled=False,
                    operational_readiness_proven=False)
    except Exception:pass
    finally:
        try:connection.rollback()
        except Exception:result=dict(status='NOT_VERIFIED',database_written=False,provider_called=False)
    return result


def main():
    mode=sys.argv[1:]
    try:
        require(mode in ([APPLY],[VERIFY]))
        require(os.environ.get('RENDER_SERVICE_ID')==SERVICE)
        # No imports of application/provider code; unused private keys are removed.
        load_inputs()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for key in ('PILOT_LOGIN_PASSWORD','PILOT_BROWSER_ENCRYPTION_KEY_B64','PILOT_BROWSER_INDEX_KEY_B64'):
            os.environ.pop(key,None)
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        require(cfg.get('dbname')==DATABASE and bool(cfg.get('user')) and bool(cfg.get('host'))
                and not cfg.get('service') and not cfg.get('hostaddr') and ',' not in cfg['host'])
        def connect(readonly):
            return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',
                connect_timeout=5,autocommit=False,options=
                '-c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=2000 '
                '-c idle_in_transaction_session_timeout=15000 -c default_transaction_read_only='+('on' if readonly else 'off'))
        if mode==[APPLY]:
            con=connect(False)
            try:result=apply(con,expected_user=cfg['user'])
            finally:con.close()
            print('CHANGE_SCHEMA_DELTA_APPLY '+json.dumps(result,sort_keys=True),flush=True)
            if result['status'] not in ('SCHEMA_DELTA_COMMITTED','ALREADY_APPLIED_NO_DDL'):
                return 1  # Unknown commit: no automatic DDL retry.
        con=connect(True)
        try:result=verify(con,expected_user=cfg['user'])
        finally:con.close()
        print('CHANGE_SCHEMA_DELTA_VERIFY '+json.dumps(result,sort_keys=True),flush=True)
        return 0 if result['status']=='SCHEMA_DELTA_VERIFIED' else 1
    except Exception:
        print('CHANGE_SCHEMA_DELTA_EXECUTION '+json.dumps(dict(status='NOT_VERIFIED',stage='inputs_or_connection',provider_called=False,retry_allowed=False)),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
