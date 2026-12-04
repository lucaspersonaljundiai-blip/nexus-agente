"""Administrative renewal safety; synthetic keys/consent evidence only.

PG cases require the existing v7_disposable DB and run serially. They never
connect to the operational database, Google, Meta, or any credential provider.
"""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import v8_calendar_policy_renewal as renewal
from scripts.v6_write_enrollment_policy_once import enrollment_payload


NOW = datetime(2026,11,20,11,7,0,tzinfo=timezone.utc)
OLD = datetime(2026,11,20,0,58,25,917634,tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]
DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')


def environment():
    binding = dict(operator_id='synthetic-owner', clinic_id=renewal.CLINIC,
        calendar_id=renewal.CALENDAR, google_account='synthetic-google-account',
        professional_id='synthetic-professional', unit_id='synthetic-unit',
        enrollment_reference='synthetic-existing-write-enrollment')
    return {'RENDER_SERVICE_ID':renewal.WORKER, 'NEXUS_V6_PRIVATE_PILOT_APPROVED':'YES',
        renewal.OPT_IN:'YES', 'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([binding]),
        'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
        'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode()}


def request(now=NOW):
    return renewal.RenewalRequest('synthetic-new-solo-request-20261120',now,
        now+timedelta(hours=24),hashlib.sha256(b'synthetic explicit new bounded solo request').hexdigest())


class FakeDatabase:
    """Transactional DB port; real policy encryption is authenticated by the SUT."""
    def __init__(self):
        self.env = environment()
        self.locator, envelope = enrollment_payload(self.env)
        self.policy = (84,OLD,*renewal._CLOSED_FLAGS,*envelope)
        self.now = NOW
        self.grant, self.review, self.receipt = None, None, None
        self.queries, self.connections = [], []
        self.identity = (renewal.DATABASE,renewal.OWNER,renewal.OWNER)
        self.blocks = {'v6':(False,)*5, 'v8':(False,)*3, 'enrollment':(False,)*3,
                       'media':(False,), 'intake':(False,)}
        self.tables = {'nexus_v6_test.media_attempts', 'nexus_v7_test.v8_intake_states',
            'nexus_v7_test.v8_intake_inbox','nexus_v7_test.v8_intake_events','nexus_v7_test.v8_intake_outbox'}
        self.advisory_ok, self.custody_ok, self.trigger_ok = True, True, True
        self.concurrent_grants = 0
        self.audit_error, self.revision_bump, self.commit_error = False, True, None

    def connect(self):
        conn = FakeConnection(self)
        self.connections.append(conn)
        return conn

    def prepare(self):
        result = renewal.prepare_renewal(self.connect,self.env,request(),
            expected_revision=84,expected_valid_until=OLD)
        assert result['status']=='PLAN_PREPARED_NOT_APPROVED', result
        return result['plan']

    def administrative_records(self, plan):
        # Test fixture, deliberately outside the implementation. Production
        # recording requires the independent administrator's actual evidence.
        self.grant = (renewal._time(plan['requested_at']),renewal.PURPOSE,self.locator,
            plan['config_sha256'],renewal._time(plan['requested_at']),renewal._time(plan['new_valid_until']),
            plan['request_evidence_sha256'],renewal.OWNER,self.now)
        self.review = (plan['request_ref'],renewal.plan_sha256(plan),'e'*64,renewal.OWNER,
                       self.now+timedelta(milliseconds=500))
        self.now += timedelta(seconds=1)


class FakeConnection:
    autocommit = False
    def __init__(self, db):
        self.db = db
        self.pending_policy, self.pending_receipt = db.policy, db.receipt
        self.readonly, self.commits, self.rollbacks, self.closed = False, 0, 0, False
    def cursor(self): return FakeCursor(self)
    def commit(self):
        self.commits += 1
        if self.db.commit_error == 'before': raise OSError('synthetic lost commit')
        self.db.policy, self.db.receipt = self.pending_policy, self.pending_receipt
        if self.db.commit_error == 'after': raise OSError('synthetic lost acknowledgement')
    def rollback(self): self.rollbacks += 1
    def close(self): self.closed = True


class FakeCursor:
    def __init__(self, conn): self.conn, self.row, self.rows = conn, None, []
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def fetchone(self): return self.row
    def fetchall(self): return self.rows
    def execute(self, sql, args=()):
        db, conn = self.conn.db, self.conn
        db.queries.append(sql)
        self.row, self.rows = None, []
        if 'oauth_v1.credentials' in sql:
            raise AssertionError('The renewal must never access a token table')
        if conn.readonly and sql.startswith(('UPDATE','INSERT','DELETE','LOCK')):
            raise AssertionError('Readonly preflight attempted a write')
        if sql.startswith('SET TRANSACTION'): conn.readonly=True
        elif sql == 'SELECT current_database(),current_user,session_user': self.row=db.identity
        elif sql == 'SELECT clock_timestamp()': self.row=(db.now,)
        elif sql.startswith('SELECT to_regclass'): self.row=(args[0] in db.tables,)
        elif sql.startswith('SELECT revision,valid_until'): self.row=conn.pending_policy
        elif sql.startswith('SELECT EXISTS(SELECT 1 FROM nexus_v6_test.runs'): self.row=db.blocks['v6']
        elif sql.startswith('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_epochs'): self.row=db.blocks['v8']
        elif sql.startswith('SELECT EXISTS(SELECT 1 FROM nexus_v6_google_write_oauth_v1.credential_locks'):
            self.row=db.blocks['enrollment']
        elif sql.startswith('SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts'): self.row=db.blocks['media']
        elif sql.startswith('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_outbox'): self.row=db.blocks['intake']
        elif sql.startswith('SELECT pg_try_advisory_xact_lock'): self.row=(db.advisory_ok,)
        elif sql.startswith('LOCK TABLE'): pass
        elif sql.startswith('SELECT session_id'): self.rows=[('old-booked-session',)]
        elif sql.startswith('SELECT intake_id'): self.rows=[('new-solo-intake',)]
        elif sql.startswith('SELECT pg_get_userbyid'): self.row=(db.custody_ok,)*3
        elif sql.startswith('SELECT tgname'):
            self.rows=[(n,) for n in ('policy_revision','grant_administrator','grants_immutable',
                'review_administrator','reviews_immutable','renewal_administrator','renewals_immutable')] if db.trigger_ok else []
        elif sql.startswith('SELECT review_ref,plan_sha256,binding_hash'): self.row=conn.pending_receipt
        elif sql.startswith('SELECT requested_at,purpose'): self.row=db.grant
        elif sql.startswith('SELECT request_ref,plan_sha256,review_evidence_sha256'): self.row=db.review
        elif sql.startswith('SELECT count(*)'): self.row=(db.concurrent_grants,)
        elif sql.startswith('UPDATE '+renewal.POLICY):
            p=conn.pending_policy
            if args[1:4] != (db.locator,p[0],p[1]) or args[4:] != p[10:]:
                return
            conn.pending_policy=(p[0]+(1 if db.revision_bump else 0),args[0],*p[2:])
            self.row=conn.pending_policy
        elif sql.startswith('INSERT INTO '+renewal.SCHEMA+'.renewals'):
            if db.audit_error: raise RuntimeError('synthetic audit error')
            req,review,sha,binding,config,oldrev,newrev,olduntil,newuntil,envelope=args
            conn.pending_receipt=(review,sha,binding,config,oldrev,newrev,olduntil,newuntil,envelope,renewal.OWNER,db.now)
            self.row=(db.now,renewal.OWNER)
        else: raise AssertionError('Unexpected query '+sql)


class RenewalPureAndFakeTests(unittest.TestCase):
    def setUp(self): self.db=FakeDatabase()

    def approved(self):
        plan=self.db.prepare(); self.db.administrative_records(plan)
        return plan

    def apply(self,plan):
        return renewal.apply_renewal(self.db.connect,self.db.env,plan,review_ref='synthetic-exact-review')

    def test_prepare_is_readonly_and_confers_no_consent(self):
        before=self.db.policy
        plan=self.db.prepare()
        self.assertEqual(plan['expected_revision'],84)
        self.assertEqual(renewal._time(plan['new_valid_until']),NOW+timedelta(hours=24))
        self.assertIsNone(self.db.grant)
        self.assertEqual(self.db.policy,before)
        self.assertTrue(all(c.readonly and c.commits==0 and c.rollbacks==1 for c in self.db.connections))
        self.assertFalse(any(q.startswith(('INSERT','UPDATE','DELETE','LOCK')) for q in self.db.queries))
        self.assertNotIn('synthetic-google-account',json.dumps(plan))
        self.assertNotIn('credential_ref',plan)

    def test_only_expiry_and_revision_change_and_audit_is_atomic(self):
        plan=self.approved(); before=self.db.policy
        result=self.apply(plan)
        self.assertEqual(result['status'],'RENEWAL_COMMIT_ACK')
        self.assertEqual(result['provider_requests'],0)
        self.assertEqual(self.db.policy[0],85)
        self.assertEqual(self.db.policy[1],renewal._time(plan['new_valid_until']))
        self.assertEqual(self.db.policy[2:],before[2:])
        self.assertEqual(self.db.receipt[1],renewal.plan_sha256(plan))
        changes=[q for q in self.db.queries if q.startswith(('UPDATE','INSERT','DELETE'))]
        self.assertEqual(len(changes),2)
        self.assertTrue(changes[0].startswith('UPDATE '+renewal.POLICY+' SET valid_until=%s WHERE'))
        self.assertFalse(any('.credentials' in q for q in self.db.queries))

    def test_optin_alone_and_self_constructed_plan_are_not_approval(self):
        plan=self.db.prepare()
        self.assertEqual(self.apply(plan)['status'],'NEW_ADMINISTRATIVE_GRANT_REQUIRED')
        self.db.administrative_records(plan); self.db.review=None
        self.assertEqual(self.apply(plan)['status'],'EXACT_PLAN_REVIEW_REQUIRED')
        self.assertEqual(self.db.policy[0],84)

    def test_disabled_or_wrong_worker_never_opens_connection(self):
        plan=self.approved()
        self.db.env[renewal.OPT_IN]='NO'
        before=len(self.db.connections)
        self.assertEqual(self.apply(plan)['status'],'OWNER_RENEWAL_DISABLED')
        self.assertEqual(len(self.db.connections),before)
        self.db.env[renewal.OPT_IN]='YES'; self.db.env['RENDER_SERVICE_ID']='other-worker'
        self.assertEqual(self.apply(plan)['status'],'EXACT_PRIVATE_WORKER_REQUIRED')
        self.assertEqual(len(self.db.connections),before)

    def test_runtime_owner_impersonation_or_missing_trigger_denied(self):
        for kind in ('identity','custody','trigger'):
            with self.subTest(kind=kind):
                self.db=FakeDatabase(); plan=self.approved()
                if kind=='identity': self.db.identity=(renewal.DATABASE,'nexus_v6_runtime',renewal.OWNER)
                elif kind=='custody': self.db.custody_ok=False
                else: self.db.trigger_ok=False
                self.assertNotEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
                self.assertEqual(self.db.policy[0],84)

    def test_every_effect_flag_and_pause_revocation_is_exact(self):
        for index in range(2,10):
            with self.subTest(index=index):
                self.db=FakeDatabase(); plan=self.approved()
                row=list(self.db.policy); row[index]=not row[index]; self.db.policy=tuple(row)
                self.assertEqual(self.apply(plan)['status'],'POLICY_NOT_CLOSED_AND_CONSENTED')
                self.assertFalse(any(q.startswith('UPDATE') for q in self.db.queries))

    def test_all_active_unknown_effects_and_enrollment_locks_refuse(self):
        for group in self.db.blocks:
            for index in range(len(self.db.blocks[group])):
                with self.subTest(group=group,index=index):
                    self.db=FakeDatabase(); plan=self.approved()
                    flags=list(self.db.blocks[group]); flags[index]=True; self.db.blocks[group]=tuple(flags)
                    self.assertNotEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
                    self.assertEqual(self.db.policy[0],84)

    def test_concurrent_leader_or_administrative_grant_refuses(self):
        plan=self.approved(); self.db.advisory_ok=False
        self.assertEqual(self.apply(plan)['status'],'CONCURRENT_ADMINISTRATIVE_RENEWAL')
        self.db.advisory_ok=True; self.db.concurrent_grants=1
        self.assertEqual(self.apply(plan)['status'],'CONCURRENT_ADMINISTRATIVE_GRANT')
        self.assertEqual(self.db.policy[0],84)

    def test_revision_expiry_config_and_envelope_cas(self):
        for change in ('revision','expiry','envelope','config'):
            with self.subTest(change=change):
                self.db=FakeDatabase(); plan=self.approved(); row=list(self.db.policy)
                if change=='revision': row[0]+=1
                elif change=='expiry': row[1]+=timedelta(seconds=1)
                elif change=='envelope': row[10:]=enrollment_payload(self.db.env)[1]
                else: plan=dict(plan,config_sha256='0'*64)
                self.db.policy=tuple(row)
                self.assertNotEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
                self.assertFalse(any(q.startswith('UPDATE') for q in self.db.queries))

    def test_bounded_request_requires_new_evidence_and_timestamp(self):
        snapshot=dict(revision=84,valid_until=OLD,envelope_sha256='f'*64)
        cases=[renewal.RenewalRequest('new-test-request',NOW,NOW+timedelta(days=365,seconds=1),'a'*64),
            renewal.RenewalRequest('new-test-request',NOW+timedelta(seconds=1),NOW+timedelta(hours=23),'a'*64),
            renewal.RenewalRequest(renewal.REFERENCE,NOW,NOW+timedelta(hours=24),'a'*64),
            renewal.RenewalRequest('new-test-request',OLD-timedelta(seconds=1),NOW+timedelta(hours=1),'a'*64),
            renewal.RenewalRequest('new-test-request',NOW,NOW+timedelta(hours=24),'a'*64,'production'),
            renewal.RenewalRequest('new-test-request',NOW.replace(tzinfo=None),NOW+timedelta(hours=24),'a'*64)]
        for value in cases:
            with self.subTest(request=value), self.assertRaises(renewal.RenewalDenied):
                renewal.build_plan(snapshot,value,binding_hash='b'*64,config_sha256='c'*64,
                    database_now=NOW,expected_revision=84,expected_valid_until=OLD)

    def test_long_window_is_accepted_up_to_exactly_365_days_and_no_further(self):
        snapshot=dict(revision=84,valid_until=OLD,envelope_sha256='f'*64)
        kw=dict(binding_hash='b'*64,config_sha256='c'*64,database_now=NOW,expected_revision=84,expected_valid_until=OLD)
        ok=renewal.RenewalRequest('new-test-request',NOW,NOW+timedelta(days=365),'a'*64)
        plan=renewal.build_plan(snapshot,ok,**kw)
        self.assertEqual(renewal._time(plan['new_valid_until']),NOW+timedelta(days=365))
        self.assertEqual(renewal.MAX_DURATION,timedelta(days=365))

    def test_exact_review_cannot_approve_different_plan_or_old_request(self):
        for kind in ('review_hash','request_digest','scope','expired_plan'):
            with self.subTest(kind=kind):
                self.db=FakeDatabase(); plan=self.approved()
                if kind=='review_hash': self.db.review=(self.db.review[0],'0'*64,*self.db.review[2:])
                elif kind=='request_digest': plan=dict(plan,request_evidence_sha256='0'*64)
                elif kind=='scope': self.db.grant=(*self.db.grant[:2],b'x'*32,*self.db.grant[3:])
                else: self.db.now+=timedelta(minutes=11)
                self.assertNotEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
                self.assertEqual(self.db.policy[0],84)

    def test_atomic_audit_failure_and_missing_revision_bump_roll_back(self):
        for kind in ('audit','revision'):
            with self.subTest(kind=kind):
                self.db=FakeDatabase(); plan=self.approved()
                if kind=='audit': self.db.audit_error=True
                else: self.db.revision_bump=False
                self.assertNotEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
                self.assertEqual(self.db.policy[0],84)
                self.assertIsNone(self.db.receipt)
                self.assertEqual(self.db.connections[-1].rollbacks,1)

    def test_commit_ack_loss_never_retries_and_readback_is_exact(self):
        for kind,status in (('before','NOT_APPLIED_VERIFIED_NO_AUTO_RETRY'),('after','APPLIED_VERIFIED')):
            with self.subTest(kind=kind):
                self.db=FakeDatabase(); plan=self.approved(); self.db.commit_error=kind
                result=self.apply(plan)
                self.assertEqual(result['status'],'COMMIT_UNKNOWN_NO_RETRY')
                self.assertIsNone(result['writes'])
                self.assertEqual(self.db.connections[-1].commits,1)
                self.assertEqual(self.db.connections[-1].rollbacks,0)
                result=renewal.reconcile_renewal(self.db.connect,self.db.env,plan)
                self.assertEqual(result['status'],status)
                self.assertEqual(sum(q.startswith('UPDATE') for q in self.db.queries),1)

    def test_idempotent_receipt_never_renews_twice_and_drift_requires_review(self):
        plan=self.approved()
        self.assertEqual(self.apply(plan)['status'],'RENEWAL_COMMIT_ACK')
        self.assertEqual(self.apply(plan)['status'],'ALREADY_APPLIED_VERIFIED')
        self.assertEqual(sum(q.startswith('UPDATE') for q in self.db.queries),1)
        self.db.policy=(99,*self.db.policy[1:])
        self.assertEqual(renewal.reconcile_renewal(self.db.connect,self.db.env,plan)['status'],'RECONCILIATION_REQUIRED')
        self.assertEqual(self.apply(plan)['status'],'RECONCILIATION_REQUIRED')

    def test_optional_intake_schema_must_be_complete(self):
        self.db.tables.remove('nexus_v7_test.v8_intake_events')
        result=renewal.prepare_renewal(self.db.connect,self.db.env,request(),expected_revision=84,expected_valid_until=OLD)
        self.assertEqual(result['status'],'PARTIAL_INTAKE_SCHEMA')


@unittest.skipUnless(DSN,'Disposable PostgreSQL DSN not configured')
class RenewalPostgresTests(unittest.TestCase):
    """Real SQL/trigger/transaction gate, only on the existing disposable DB."""
    @classmethod
    def setUpClass(cls):
        import psycopg
        from tests.test_v8_session_store import SessionPgTests
        cls.psycopg=psycopg
        # The reused fixture independently rejects every non-disposable DB.
        SessionPgTests.setUpClass()
        cls.fixture=SessionPgTests()
        cls.fixture.psycopg=psycopg
        with cls.fixture.connect() as conn:
            if conn.execute('SELECT current_database(),current_user,session_user').fetchone()!=('v7_disposable',renewal.OWNER,renewal.OWNER):
                raise RuntimeError('Exact disposable owner required')
            from nexus_integrado.nexus_adaptacao.google_write_policy_pg import SCHEMA_SQL
            conn.execute('DROP SCHEMA IF EXISTS nexus_v6_google_write_policy_v1 CASCADE')
            conn.execute(SCHEMA_SQL.replace('nexus_google_write_policy_v1','nexus_v6_google_write_policy_v1'))
            conn.execute('ALTER TABLE '+renewal.POLICY+' ADD COLUMN cancel_authorized BOOLEAN NOT NULL DEFAULT FALSE, '
                         'ADD COLUMN reschedule_authorized BOOLEAN NOT NULL DEFAULT FALSE')
            conn.execute('REVOKE ALL ON '+renewal.POLICY+' FROM PUBLIC,nexus_v6_runtime')
            conn.execute('CREATE SCHEMA IF NOT EXISTS nexus_v6_google_write_oauth_v1')
            conn.execute('CREATE TABLE IF NOT EXISTS nexus_v6_google_write_oauth_v1.credential_locks '
                         '(binding_hash BYTEA PRIMARY KEY,owner_hash BYTEA NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS nexus_v6_google_write_oauth_v1.intents '
                         '(state_hash BYTEA PRIMARY KEY)')

    def connect(self): return self.fixture.connect()

    def setUp(self):
        self.env=environment()
        with self.connect() as conn:
            # Immutable operational history is never truncated by the helper.
            # This owner fixture recreates only disposable approval evidence.
            conn.execute('DROP SCHEMA IF EXISTS nexus_v8_policy_renewal CASCADE')
            conn.execute((ROOT/'migrations/v8_calendar_policy_renewal.sql').read_text())
            conn.execute('TRUNCATE nexus_v6_test.runs CASCADE')
            if conn.execute("SELECT to_regclass('nexus_v7_test.v8_intake_states')").fetchone()[0] is not None:
                conn.execute('TRUNCATE nexus_v7_test.v8_intake_states CASCADE')
            conn.execute('TRUNCATE nexus_v7_test.media_assets')
            conn.execute('TRUNCATE nexus_v6_google_write_oauth_v1.credential_locks,nexus_v6_google_write_oauth_v1.intents')
            conn.execute('DELETE FROM '+renewal.POLICY)
            self.locator,envelope=enrollment_payload(self.env)
            now=conn.execute('SELECT clock_timestamp()').fetchone()[0]
            self.old=now-timedelta(hours=1)
            self.revision=conn.execute('INSERT INTO '+renewal.POLICY+' (binding_hash,revision,valid_until,'
                'write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,'
                'cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext) '
                'VALUES(%s,1,%s,TRUE,TRUE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,%s,%s,%s) RETURNING revision',
                (self.locator,self.old,*envelope)).fetchone()[0]
            self.request=request(now-timedelta(seconds=1))
        # Test-only principal target; production DATABASE is never broadened.
        self.principal_patch=patch.object(renewal,'DATABASE','v7_disposable')
        self.principal_patch.start(); self.addCleanup(self.principal_patch.stop)
        result=renewal.prepare_renewal(self.connect,self.env,self.request,
            expected_revision=self.revision,expected_valid_until=self.old)
        self.assertEqual(result['status'],'PLAN_PREPARED_NOT_APPROVED',result)
        self.plan=result['plan']
        with self.connect() as conn:
            conn.execute('INSERT INTO '+renewal.SCHEMA+'.admin_grants '
                '(request_ref,requested_at,purpose,binding_hash,config_sha256,valid_from,valid_until,request_evidence_sha256) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',(self.plan['request_ref'],self.request.requested_at,
                 renewal.PURPOSE,self.locator,self.plan['config_sha256'],self.request.requested_at,
                 self.request.valid_until,self.request.request_evidence_sha256))
            conn.execute('INSERT INTO '+renewal.SCHEMA+'.plan_reviews '
                '(review_ref,request_ref,plan_sha256,review_evidence_sha256) VALUES(%s,%s,%s,%s)',
                ('synthetic-pg-review',self.plan['request_ref'],renewal.plan_sha256(self.plan),'d'*64))

    def apply(self, connect=None):
        return renewal.apply_renewal(connect or self.connect,self.env,self.plan,review_ref='synthetic-pg-review')

    def test_real_cas_revision_trigger_preserves_ciphertext_flags_and_immutable_audit(self):
        with self.connect() as conn:
            before=conn.execute('SELECT '+renewal._COLUMNS+' FROM '+renewal.POLICY).fetchone()
        result=self.apply()
        self.assertEqual(result['status'],'RENEWAL_COMMIT_ACK',result)
        with self.connect() as conn:
            after=conn.execute('SELECT '+renewal._COLUMNS+' FROM '+renewal.POLICY).fetchone()
        self.assertGreater(after[0],before[0]); self.assertEqual(after[2:],before[2:])
        self.assertEqual(after[1],self.request.valid_until)
        for table in ('admin_grants','plan_reviews','renewals'):
            for sql in ('UPDATE '+renewal.SCHEMA+'.'+table+' SET recorded_by=recorded_by',
                        'DELETE FROM '+renewal.SCHEMA+'.'+table,
                        'TRUNCATE '+renewal.SCHEMA+'.'+table+' CASCADE'):
                with self.subTest(sql=sql), self.assertRaises(self.psycopg.Error), self.connect() as conn:
                    conn.execute(sql)
        self.assertEqual(self.apply()['status'],'ALREADY_APPLIED_VERIFIED')

    def test_real_concurrent_metadata_change_fails_cas(self):
        with self.connect() as conn:
            conn.execute('UPDATE '+renewal.POLICY+' SET valid_until=valid_until')
        self.assertEqual(self.apply()['status'],'EXPECTED_POLICY_CHANGED')
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM '+renewal.SCHEMA+'.renewals').fetchone(),(0,))

    def test_real_unknown_commit_readback_uses_atomic_audit(self):
        case=self
        class LostAcknowledgement:
            autocommit=False
            def __init__(self): self.conn=case.connect(); self.commits=0
            def cursor(self): return self.conn.cursor()
            def commit(self):
                self.commits+=1; self.conn.commit(); raise OSError('synthetic lost commit acknowledgement')
            def rollback(self): self.conn.rollback()
            def close(self): self.conn.close()
        conn=LostAcknowledgement()
        self.assertEqual(self.apply(lambda:conn)['status'],'COMMIT_UNKNOWN_NO_RETRY')
        self.assertEqual(conn.commits,1)
        self.assertEqual(renewal.reconcile_renewal(self.connect,self.env,self.plan)['status'],'APPLIED_VERIFIED')

    def test_real_unknown_outbound_effect_blocks_and_owner_boundary_rejects_runtime(self):
        with self.connect() as conn:
            conn.execute("INSERT INTO nexus_v7_test.media_assets(phone_id,asset_sha256,asset_size,state) "
                         "VALUES(%s,%s,1,'UNKNOWN')",(renewal.PHONE,'a'*64))
        self.assertEqual(self.apply()['status'],'ENROLLMENT_OR_MEDIA_UNCERTAIN')
        # Authenticate with the fixture's independently supplied runtime DSN.
        # The operational owner intentionally need not be a member of runtime.
        self.assertEqual(self.apply(self.fixture.runtime_connect)['status'],'OWNER_CAPABILITY_REQUIRED')


if __name__=='__main__':
    unittest.main()
