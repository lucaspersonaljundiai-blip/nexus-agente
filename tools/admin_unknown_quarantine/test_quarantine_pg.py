"""OPT-IN LOCAL disposable PostgreSQL harness; never starts a server.

Default: skipped without importing psycopg or opening a socket. A future operator
must provision an EMPTY dedicated database and fixture-only owner beforehand.
This file is prepared, not evidence that PostgreSQL validation was performed.
No NEXUS/Render/Google endpoint or application credential is accepted.
"""
import os
import re
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from datetime import timedelta

from quarantine_plan import Fence,Observation,ASSERTIONS,EVIDENCE,plan,HISTORICAL,classify_completion

OPT_IN='LOCAL_DISPOSABLE_FIXTURE_ONLY'
FIXTURE_USER='nexus_quarantine_fixture'
SCHEMAS=('nexus_pilot_refresh_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_google_write_policy_v1','morpheus_changes_v1')
PUBLIC_TABLES=('nexus_family_pilot_window_history','trinity_test_booking_claim','nexus_family_calendar_writes')


def validated_local_target(raw):
    """No DNS outside loopback, service alias, Unix socket, password or options."""
    if type(raw) is not str:raise ValueError('Dedicated localhost fixture URL required')
    u=urlsplit(raw)
    if (u.scheme!='postgresql' or u.hostname not in ('127.0.0.1','localhost')
            or u.username!=FIXTURE_USER or u.password is not None or u.query or u.fragment
            or u.port is None or not 1024<=u.port<=65535
            or not re.fullmatch(r'/nexus_quarantine_fixture_[0-9a-f]{12}',u.path)):
        raise ValueError('Only explicit dedicated localhost fixture is permitted')
    return dict(host='127.0.0.1',hostaddr='127.0.0.1',port=u.port,user=FIXTURE_USER,
        dbname=u.path[1:],connect_timeout=3,passfile='/dev/null',sslmode='disable',
        application_name='quarantine_local_fixture_only',
        options='-c search_path=pg_catalog,public -c statement_timeout=5000 -c lock_timeout=1000')


def connect_fixture(target):
    import psycopg  # optional dependency, loaded only after explicit opt-in/guard
    # Do not inherit PGSERVICE/PGPASSWORD/passfile/client certificates or targets.
    with patch.dict(os.environ,{},clear=True):
        conn=psycopg.connect(**target,autocommit=False)
    return conn


def assert_empty_dedicated(conn,target):
    with conn.cursor() as cur:
        cur.execute('SELECT current_database(),current_user,session_user,inet_server_addr()::text')
        row=cur.fetchone()
        if row!=(target['dbname'],FIXTURE_USER,FIXTURE_USER,'127.0.0.1'):
            raise RuntimeError('Fixture database/session identity mismatch')
        cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname NOT IN ('public','information_schema'))")
        if cur.fetchone()!=(False,):raise RuntimeError('Fixture database is not empty; refusing cleanup or mutation')
        cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public')")
        if cur.fetchone()!=(False,):raise RuntimeError('Public schema has objects; refusing cleanup or mutation')
    conn.rollback()


FIXTURE_DDL='''
CREATE SCHEMA nexus_pilot_refresh_v1;
CREATE SCHEMA nexus_oauth_v1;
CREATE SCHEMA nexus_google_write_oauth_v1;
CREATE SCHEMA nexus_google_write_policy_v1;
CREATE SCHEMA morpheus_changes_v1;
CREATE TABLE public.nexus_family_pilot_window_history(clinic_id text,run_id text,PRIMARY KEY(clinic_id,run_id));
CREATE TABLE public.trinity_test_booking_claim(clinic_id text,state text);
CREATE TABLE public.nexus_family_calendar_writes(clinic_id text,state text);
CREATE TABLE morpheus_changes_v1.operations(clinic text,state text);
CREATE TABLE morpheus_changes_v1.bookings(clinic text,pending text);
CREATE TABLE nexus_pilot_refresh_v1.fences(
 group_id bytea PRIMARY KEY,clinic_id text,run_id text,generation bigint,state text,
 owner_nonce text,custodian_nonce text,maintenance_until timestamptz,authority_until timestamptz,
 refresh_ready_until timestamptz,lock_anchor boolean,read_refresh_authorized boolean,write_refresh_authorized boolean,
 CHECK(state IN ('RUNNING','DRAINING','DRAINED','REFRESHING','UNKNOWN','CLOSED')),
 CHECK((state='RUNNING' AND owner_nonce IS NULL AND maintenance_until IS NULL)
    OR (state<>'RUNNING' AND owner_nonce IS NOT NULL AND maintenance_until IS NOT NULL)));
CREATE TABLE nexus_pilot_refresh_v1.operations(group_id bytea);
CREATE TABLE nexus_pilot_refresh_v1.private_approvals(group_id bytea,run_id text,custodian_nonce text,
 execution_claim_nonce text,execution_claimed_at timestamptz);
CREATE TABLE nexus_oauth_v1.enrollment_locks(binding_hash bytea);
CREATE TABLE nexus_google_write_oauth_v1.credential_locks(binding_hash bytea);
CREATE TABLE nexus_google_write_policy_v1.policies(binding_hash bytea PRIMARY KEY,revision bigint,create_authorized boolean);
'''


def audit_proposal_ddl():
    lines=Path(__file__).with_name('quarantine_audit_REVIEW_ONLY.sql').read_text().splitlines()
    if sum(x.strip()=='BEGIN;' for x in lines)!=1 or sum(x.strip()=='ROLLBACK;' for x in lines)!=1:
        raise RuntimeError('Review-only DDL transaction wrapper changed')
    # Execute only inside this harness's explicit fixture transaction.
    return '\n'.join(x for x in lines if x.strip() not in ('BEGIN;','ROLLBACK;'))


@unittest.skipUnless(os.environ.get('NEXUS_QUARANTINE_PG_OPT_IN')==OPT_IN,
                     'PostgreSQL fixture disabled; no connection attempted')
class PostgreSQLQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.target=validated_local_target(os.environ.get('NEXUS_QUARANTINE_PG_DSN'))
        self.conn=connect_fixture(self.target)
        self.created=False
        self.addCleanup(self.cleanup_fixture)
        assert_empty_dedicated(self.conn,self.target)
        with self.conn.cursor() as cur:
            cur.execute(FIXTURE_DDL)
            cur.execute(audit_proposal_ddl())
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            self.fence=Fence(b'g'*32,'fixture-clinic','fixture-run',2,'a'*64,'b'*64,
                now-timedelta(minutes=3),now+timedelta(minutes=40))
            self.obs=Observation(self.fence,now,'c'*64,b'g'*32,b'w'*32,b'p'*32,4,False,
                now+timedelta(minutes=30),now+timedelta(minutes=30),ASSERTIONS,
                'READ_24H_SUCCESS_NOT_AVAILABILITY_NOT_WRITE',tuple((k,'d'*64) for k in sorted(EVIDENCE)))
            self.rid='e'*64
            cur.execute('INSERT INTO public.nexus_family_pilot_window_history VALUES(%s,%s)',('fixture-clinic','fixture-run'))
            cur.execute('INSERT INTO nexus_pilot_refresh_v1.fences VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,TRUE,TRUE,TRUE)',
                (b'g'*32,'fixture-clinic','fixture-run',2,'UNKNOWN','a'*64,'b'*64,self.fence.maintenance_until,self.fence.authority_until))
            cur.execute('INSERT INTO nexus_pilot_refresh_v1.private_approvals VALUES(%s,%s,%s,%s,%s)',(b'g'*32,'fixture-run','b'*64,'c'*64,now))
            cur.execute('INSERT INTO nexus_google_write_policy_v1.policies VALUES(%s,4,FALSE)',(b'p'*32,))
            cur.execute('INSERT INTO nexus_pilot_refresh_v1.quarantine_attempts VALUES(%s,%s,%s,2,%s,%s,%s)',(self.rid,b'g'*32,'fixture-run','d'*64,'f'*64,now))
        self.conn.commit()
        self.created=True

    def cleanup_fixture(self):
        # Never clean objects in a pre-existing/nonempty database. Only this
        # harness's committed objects in the verified empty fixture are removed.
        try:
            self.conn.rollback()
            if self.created:
                with self.conn.cursor() as cur:
                    for schema in SCHEMAS:cur.execute('DROP SCHEMA '+schema+' CASCADE')
                    for table in PUBLIC_TABLES:cur.execute('DROP TABLE public.'+table)
                self.conn.commit()
        finally:self.conn.close()

    def prepared(self,**changes):
        with self.conn.cursor() as cur:
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        return plan(replace(self.obs,observed_at=now,**changes),reconciliation_id=self.rid,now=now)

    def execute_plan(self,p):
        with self.conn.cursor() as cur:cur.execute(p.sql,p.params);return cur.fetchall()

    def assert_original_claim_and_blocks(self,state,audit_count):
        with self.conn.cursor() as cur:
            cur.execute('SELECT state,generation,owner_nonce,custodian_nonce,maintenance_until,authority_until,refresh_ready_until FROM nexus_pilot_refresh_v1.fences')
            self.assertEqual(cur.fetchone(),(state,2,'a'*64,'b'*64,self.fence.maintenance_until,self.fence.authority_until,None))
            cur.execute('SELECT execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals')
            self.assertEqual(cur.fetchone(),('c'*64,))
            cur.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies')
            self.assertEqual(cur.fetchone(),(False,))
            cur.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.quarantine_audit')
            self.assertEqual(cur.fetchone(),(audit_count,))

    def test_committed_cas_audit_preserves_original_claim_and_blocks(self):
        self.assertEqual(self.execute_plan(self.prepared()),[(self.rid,HISTORICAL,False)])
        self.conn.commit()
        self.assert_original_claim_and_blocks('CLOSED',1)

    def test_cas_mismatch_zero_rows_and_no_effect(self):
        p=self.prepared(fence=replace(self.fence,generation=3))
        self.assertEqual(self.execute_plan(p),[])
        self.conn.rollback()
        self.assert_original_claim_and_blocks('UNKNOWN',0)

    def test_audit_failure_rolls_back_fence_update(self):
        with self.conn.cursor() as cur:
            cur.execute("CREATE FUNCTION nexus_pilot_refresh_v1.fixture_fail_insert() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fixture audit failure'; END $$")
            cur.execute('CREATE TRIGGER fixture_audit_fail BEFORE INSERT ON nexus_pilot_refresh_v1.quarantine_audit FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.fixture_fail_insert()')
        self.conn.commit()
        import psycopg
        with self.assertRaises(psycopg.Error):self.execute_plan(self.prepared())
        self.conn.rollback()
        self.assert_original_claim_and_blocks('UNKNOWN',0)

    def test_lost_commit_ack_stays_held_without_replay(self):
        self.assertEqual(self.execute_plan(self.prepared()),[(self.rid,HISTORICAL,False)])
        acknowledged=False
        try:
            self.conn.commit()
            raise ConnectionError('synthetic lost ACK after local fixture commit')
        except ConnectionError:pass
        self.assertEqual(classify_completion(commit_acknowledged=acknowledged,readback_matches=True),'HELD_UNCERTAIN_NO_RETRY')
        self.assert_original_claim_and_blocks('CLOSED',1)
        # No second CAS, marker deletion or claim reuse follows the lost ACK.

if __name__=='__main__':unittest.main(verbosity=2)
