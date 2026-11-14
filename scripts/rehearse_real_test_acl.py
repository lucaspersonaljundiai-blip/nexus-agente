"""Real PG18 tests of the Python transaction executor; fictitious local data only."""
import importlib.util
import json
import unittest
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_current_runtime_acl import replay
import apply_real_test_runtime_acl as apply

acl=private.acl
spec=importlib.util.spec_from_file_location('scope_test_fixtures',private.ROOT/'tests/test_next_pilot_scope_plan.py')
fixtures=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class RealACLExecution(unittest.TestCase):
    def setUp(self):
        if acl.FIXTURE_VERSION!=180007:raise PermissionError('Exact PG18.7 fixture required')
        with acl.conn() as con:
            for schema in ('nexus_operator_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1','nexus_approved_service_config_v1'):
                con.execute('DROP SCHEMA IF EXISTS '+schema+' CASCADE')
        private.PrivateStructureCases.setUp(self)
        self.assertEqual(private.execute(private.fixture_sql(private.PROPOSAL.read_text(),commit=True)).returncode,0)
        self.fixture=fixtures.ScopePlanTests()
        self.fixture.setUp()
        self.fixture.fields['clinic_id']=acl.CLINIC
        self.fixture.group=apply.scope._binding(apply.scope.VerifiedAccountBinding(acl.CLINIC,
            self.fixture.fields['calendar_id'],self.fixture.fields['google_account']),self.fixture.index)
        rows=self.fixture.rows()
        f=self.fixture.fields;i=self.fixture.index
        store=apply.scope.PostgresOperatorLoginStore(apply.scope.forbidden_connect,self.fixture.cipher,index_key=i)
        subject=store._index('subject',['https://accounts.google.com',f['google_account']])
        vault=apply.scope.PostgresWriteCredentialVault(apply.scope.forbidden_connect,self.fixture.cipher,index_key=i,clock=lambda:datetime.now(timezone.utc))
        wh=vault._binding_fields(f)
        rh=apply.scope._digest(i,'calendar-read-policy-binding',list(f.values()))
        ph=apply.scope._digest(i,'google-write-policy-binding-v1',list(dict(f,professional_id='profissional-piloto',unit_id='unidade-piloto').values()))
        schemas=['nexus_operator_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1','nexus_approved_service_config_v1']
        with acl.owner() as con:
            for schema in schemas:con.execute('DROP SCHEMA IF EXISTS '+schema+' CASCADE; CREATE SCHEMA '+schema)
            con.execute('CREATE TABLE nexus_operator_v1.principals(subject_hash bytea PRIMARY KEY,clinic_hash bytea,active boolean,key_id text,nonce bytea,ciphertext bytea)')
            con.execute('CREATE TABLE nexus_oauth_v1.tokens(binding_hash bytea PRIMARY KEY,key_id text,nonce bytea,ciphertext bytea); CREATE TABLE nexus_oauth_v1.enrollment_locks(binding_hash bytea)')
            con.execute('CREATE TABLE nexus_google_write_oauth_v1.credentials(binding_hash bytea PRIMARY KEY,credential_ref bytea,enrollment_hash bytea,key_id text,nonce bytea,ciphertext bytea); CREATE TABLE nexus_google_write_oauth_v1.credential_locks(binding_hash bytea)')
            con.execute('CREATE TABLE nexus_calendar_policy_v1.policies(binding_hash bytea PRIMARY KEY,valid_until timestamptz,read_authorized boolean,clinic_consented boolean,paused boolean,revoked boolean,key_id text,nonce bytea,ciphertext bytea)')
            con.execute('CREATE TABLE nexus_operator_pilot_scope_v1.scopes(binding_hash bytea); CREATE TABLE nexus_approved_service_config_v1.heads(binding_hash bytea)')
            con.execute('INSERT INTO nexus_operator_v1.principals VALUES (%s,%s,%s,%s,%s,%s)',(subject,*rows[0]))
            con.execute('INSERT INTO nexus_oauth_v1.tokens VALUES (%s,%s,%s,%s)',(self.fixture.group,*rows[1]))
            con.execute('INSERT INTO nexus_google_write_oauth_v1.credentials VALUES (%s,%s,%s,%s,%s,%s)',(wh,*rows[3]))
            expiry=datetime.now(timezone.utc)+timedelta(hours=1)
            con.execute('INSERT INTO nexus_calendar_policy_v1.policies VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',(rh,expiry,*rows[5][1:]))
            r=rows[6]
            acl.insert(con,'nexus_google_write_policy_v1.policies',dict(binding_hash=ph,revision=1,valid_until=expiry,
                write_enrollment_authorized=r[1],clinic_write_consented=r[2],create_authorized=r[3],refresh_authorized=r[4],
                cancel_authorized=r[5],reschedule_authorized=r[6],paused=r[7],revoked=r[8],key_id=r[9],nonce=r[10],ciphertext=r[11]))
        self.source=(apply.scope.ROOT/apply.scope.ACL_PATH).read_text()
        for old,new in {"'nexus_whatsapp_inbox_teste'":"'nexus_test'","'nexus_inbox_teste'":"'fixture_private_owner'",
            'AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())':'AND current_setting(\'server_version_num\')::int=180007',
            "AND :'approved_clinic_id'='nexus-piloto'":"AND :'approved_clinic_id'='clinic'"}.items():
            self.assertIn(old,self.source);self.source=self.source.replace(old,new)
        self.fp=apply.scope.fingerprint(f,self.fixture.group)

    def execute(self, con, source=None, fingerprint=None):
        return apply.apply_in_transaction(con.cursor(),self.fixture.cipher,self.fixture.index,
            self.fixture.fields,source or self.source,fingerprint or self.fp)

    def test_01_commit_and_new_readonly_catalog_match(self):
        with acl.owner() as con:
            expected,checks=self.execute(con)
            con.commit()
            con.execute('SET TRANSACTION READ ONLY')
            self.assertEqual(apply.metadata(con.cursor(),apply.targets(self.source)),expected)
            self.assertFalse(checks['operational_ready'])
            self.assertFalse(checks['pilot_started'])
            self.assertEqual(sum(x['rls_enabled'] for x in expected.values()),10)

    def test_02_wrong_fingerprint_rolls_back_without_grants(self):
        before=private.snapshot()
        with self.assertRaises(PermissionError),acl.owner() as con:self.execute(con,fingerprint='0'*64)
        self.assertEqual(private.snapshot(),before)

    def test_03_late_final_guard_failure_rolls_back_all_mutations(self):
        before=private.snapshot()
        source=self.source.replace('-- FINAL_CATALOG_GUARD:',
            'ALTER TABLE public.nexus_family_pilot_audit DISABLE ROW LEVEL SECURITY;\n-- FINAL_CATALOG_GUARD:')
        with self.assertRaises(PermissionError),acl.owner() as con:self.execute(con,source=source)
        self.assertEqual(private.snapshot(),before)

    def test_04_imminent_window_refuses_before_exclusive_lock(self):
        with acl.owner() as con:
            now=con.execute('SELECT clock_timestamp()').fetchone()[0]
            acl.insert(con,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,
                opens_at=now+timedelta(seconds=15),closes_at=now+timedelta(hours=2,seconds=15),duration_seconds=7200))
        before=private.snapshot()
        with acl.owner() as reader:
            reader.execute('SELECT count(*) FROM morpheus_changes_v1.bookings')
            with self.assertRaisesRegex(PermissionError,'Current or imminent'),acl.owner() as con:self.execute(con)
        self.assertEqual(private.snapshot(),before)

    def test_05_nonempty_private_approvals_refused(self):
        private.seed();before=private.snapshot()
        with self.assertRaises(PermissionError),acl.owner() as con:self.execute(con)
        self.assertEqual(private.snapshot(),before)

    def test_06_expired_credentials_cannot_create_operational_readiness(self):
        with acl.owner() as con:
            con.execute("UPDATE nexus_google_write_policy_v1.policies SET valid_until=clock_timestamp()-interval '1 second'")
        with acl.owner() as con:
            _,checks=self.execute(con)
            self.assertTrue(checks['proposal_binding_integrity_verified'])
            self.assertFalse(checks['operational_freshness_verified'])
            self.assertFalse(checks['operational_ready'])

    def test_07_cross_clinic_read_and_returning_after_commit(self):
        with acl.owner() as con:self.execute(con)
        with acl.owner() as con:
            for clinic in (acl.CLINIC,'foreign-clinic'):
                acl.insert(con,'public.nexus_family_pilot_audit',dict(clinic_id=clinic,event_digest=clinic,role='patient',event_kind='patient',outcome='prompt'))
        with acl.runtime() as con:
            self.assertEqual(con.execute('SELECT clinic_id FROM public.nexus_family_pilot_audit').fetchall(),[(acl.CLINIC,)])
        from psycopg.errors import InsufficientPrivilege
        with self.assertRaises(InsufficientPrivilege),acl.runtime() as con:
            con.execute("INSERT INTO public.nexus_family_pilot_audit(clinic_id,event_digest,role,event_kind,outcome) VALUES ('foreign-clinic','new','patient','patient','prompt') RETURNING clinic_id")

    def test_08_postcommit_scope_mutation_detected_by_new_snapshot(self):
        with acl.owner() as con:
            expected,_=self.execute(con)
        with acl.owner() as con:
            con.execute("ALTER POLICY pilot_runtime_fence_read ON nexus_pilot_refresh_v1.fences USING (true)")
        with acl.owner() as con:
            con.execute('SET TRANSACTION READ ONLY')
            self.assertNotEqual(apply.metadata(con.cursor(),apply.targets(self.source)),expected)


def run():
    acl.acknowledge()
    receipt=json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda:replay(acl,receipt['relations'],{})):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RealACLExecution))
    print('REAL_ACL_EXECUTOR_FIXTURE_RESULT '+json.dumps(dict(tests=result.testsRun,
        failures=len(result.failures),errors=len(result.errors),skips=len(result.skipped),connected_execution=False)),flush=True)
    return 0 if result.wasSuccessful() else 1
