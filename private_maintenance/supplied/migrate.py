#!/usr/bin/env python3
"""Single specifically authorized metadata migration; never retry uncertain COMMIT."""
import argparse
import hashlib
import os
from pathlib import Path
import re
from urllib.parse import urlsplit, unquote

HOST='dpg-dbcp0h7avr4c73ctspb0-a'
DB='nexus_whatsapp_test_inbox'
ROLE='nexus_pilot_runtime_v1'
PREIMAGE={'confirmed_create_v2_required':'73577a1f86832b0ee159b1cf0ec59dfa',
 'confirmed_create_v2_shape':'ef6265043ba6ae36f4f65e609fb7b06e',
 'create_origin_release_v1_shape':'e957c1e19181b47ebf360a70ba4f599d'}
HASHES={
 'operator_pilot_scope_v1.sql':'3dfa25e5a92e93edb2a7f99e135d73ec64c03a6150035c686af857185ec3bf5f',
 'pilot_shared_create_occupancy_v3.sql':'294c35edd8372306f2647853a8956763cc7f46b4a631cd1285c9419fe64e2294'}


def require(value):
    if not value: raise PermissionError('guard_failed')


def validate_dsn(dsn):
    p=urlsplit(dsn)
    require(p.scheme in ('postgres','postgresql') and p.hostname==HOST and
            p.port in (None,5432) and unquote(p.path)==('/'+DB) and p.username and
            unquote(p.username)!=ROLE and not p.query and not p.fragment)
    return unquote(p.username)


def load_sql():
    result=[]
    for name,digest in HASHES.items():
        raw=Path(__file__).with_name(name).read_bytes()
        require(hashlib.sha256(raw).hexdigest()==digest)
        sql=raw.decode('utf-8')
        if name.startswith('pilot_shared'):
            require(sql.count('\nBEGIN;')==1 and sql.count('\nCOMMIT;')==1)
            sql=sql.replace('\nBEGIN;','').replace('\nCOMMIT;','')
        result.append(sql)
    return result


def run_transaction(conn, expected_md5, expected_user, statements):
    commit_started=False
    try:
        with conn.cursor() as cur:
            cur.execute('''SELECT current_database()=%s, current_user=%s,
                session_user=current_user, current_user<>%s,
                (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())''',
                (DB,expected_user,ROLE))
            require(cur.fetchone()==(True,)*5)
            cur.execute('SHOW transaction_read_only'); require(cur.fetchone()==('off',))
            cur.execute('''SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_namespace
                WHERE nspname='nexus_operator_pilot_scope_v1'),
                EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=%s),
                EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=%s
                AND NOT rolsuper AND NOT rolcreaterole AND NOT rolcreatedb
                AND NOT rolreplication AND NOT rolbypassrls)''',(ROLE,ROLE))
            require(cur.fetchone()==(False,True,True))
            # Same lock ALTER needs: protects checked metadata until commit.
            cur.execute('LOCK TABLE public.trinity_test_booking_claim IN ACCESS EXCLUSIVE MODE')
            cur.execute('''SELECT c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user)
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relname='trinity_test_booking_claim' AND c.relkind='r' ''')
            require(cur.fetchone()==(True,))
            cur.execute('''SELECT conname,convalidated,pg_get_constraintdef(k.oid),md5(pg_get_constraintdef(k.oid))
                FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_class c ON c.oid=k.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relname='trinity_test_booking_claim'
                AND conname IN ('confirmed_create_v2_required','confirmed_create_v2_shape','create_origin_release_v1_shape')''')
            rows={r[0]:r[1:] for r in cur.fetchall()}
            require(set(rows)=={'confirmed_create_v2_required','confirmed_create_v2_shape','create_origin_release_v1_shape'})
            require(all(r[0] is True for r in rows.values()))
            require({k:v[2] for k,v in rows.items()}==PREIMAGE)
            old=rows['create_origin_release_v1_shape']
            require(old[2]==expected_md5 and re.search(r'occupancy_version\s*=\s*2\b',old[1]) is not None)
            before_other={k:v[2] for k,v in rows.items() if k!='create_origin_release_v1_shape'}
            for sql in statements: cur.execute(sql)
            cur.execute('GRANT USAGE ON SCHEMA nexus_operator_pilot_scope_v1 TO nexus_pilot_runtime_v1')
            cur.execute('GRANT SELECT ON TABLE nexus_operator_pilot_scope_v1.scopes TO nexus_pilot_runtime_v1')
            cur.execute('''SELECT has_schema_privilege(%s,n.oid,'USAGE'),
                has_schema_privilege(%s,n.oid,'CREATE'),has_schema_privilege(%s,n.oid,'USAGE WITH GRANT OPTION'),
                pg_has_role(%s,n.nspowner,'MEMBER') FROM pg_catalog.pg_namespace n
                WHERE n.nspname='nexus_operator_pilot_scope_v1' ''',(ROLE,)*4)
            require(cur.fetchone()==(True,False,False,False))
            cur.execute('''SELECT has_table_privilege(%s,c.oid,'SELECT'),
                pg_has_role(%s,c.relowner,'MEMBER') FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='nexus_operator_pilot_scope_v1' AND c.relname='scopes' ''',(ROLE,ROLE))
            require(cur.fetchone()==(True,False))
            for privilege in ('INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER','SELECT WITH GRANT OPTION'):
                cur.execute('SELECT has_table_privilege(%s,%s,%s)',(ROLE,'nexus_operator_pilot_scope_v1.scopes',privilege))
                require(cur.fetchone()==(False,))
            for privilege in ('USAGE','SELECT','UPDATE'):
                cur.execute('SELECT has_sequence_privilege(%s,%s,%s)',(ROLE,'nexus_operator_pilot_scope_v1.revision_seq',privilege))
                require(cur.fetchone()==(False,))
            cur.execute('''SELECT conname,convalidated,pg_get_constraintdef(k.oid),md5(pg_get_constraintdef(k.oid))
                FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_class c ON c.oid=k.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relname='trinity_test_booking_claim'
                AND conname IN ('confirmed_create_v2_required','confirmed_create_v2_shape','create_origin_release_v1_shape')''')
            after={r[0]:r[1:] for r in cur.fetchall()}
            require(set(after)==set(rows) and all(v[0] is True for v in after.values()))
            require(all(after[k][2]==v for k,v in before_other.items()))
            require(after['create_origin_release_v1_shape'][2]!=expected_md5)
        commit_started=True
        conn.commit()
        return 'COMMITTED'
    except Exception:
        if commit_started:
            # A lost acknowledgment cannot establish rollback. Never auto-retry.
            return 'COMMIT_UNCERTAIN_DO_NOT_RETRY_VERIFY_METADATA'
        try:
            conn.rollback()
            return 'ROLLED_BACK_NO_COMMIT_ATTEMPTED'
        except Exception:
            return 'NO_COMMIT_ATTEMPTED_CONNECTION_FAILED_VERIFY_METADATA'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-constraint-md5',default=PREIMAGE['create_origin_release_v1_shape'])
    args=parser.parse_args()
    conn=None
    try:
        require(re.fullmatch('[0-9a-f]{32}',args.expected_constraint_md5) is not None)
        statements=load_sql()
        dsn=os.environ.get('NEXUS_META_POSTGRES_DSN','')
        user=validate_dsn(dsn)
        from nexus_adaptacao.google_service_scram_pg import connect_service
        conn=connect_service(dsn,host=HOST,port=5432,dbname=DB,user=user,sslmode='require',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog,public -c statement_timeout=30000 -c lock_timeout=3000 -c idle_in_transaction_session_timeout=15000')
        status=run_transaction(conn,args.expected_constraint_md5,user,statements)
    except Exception:
        status='PRECHECK_FAILED_NO_COMMIT_ATTEMPTED'
    finally:
        if conn is not None:
            try: conn.close()
            except Exception: pass
    print(status)
    return 0 if status=='COMMITTED' else 1

if __name__=='__main__': raise SystemExit(main())
