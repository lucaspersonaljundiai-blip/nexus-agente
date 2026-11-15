"""Eight activation ACL/RLS cases, exact pinned disposable PostgreSQL only.
No product edits, external services, deployment, or old test-suite invocation.
"""
import os,sys,json,hashlib,subprocess,tempfile,time,unittest,re
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(HERE/'fullflow_fixture'),str(ROOT/'private_maintenance'),str(ROOT/'private_maintenance/supplied')]
from test_real_pg import DSN,BASE,conn
import manual_cancel_pg16 as base
import manual_reschedule_pg16 as move
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
import concrete_wiring
ROLE='nexus_pilot_runtime_v1';OWNER='fixture_private_owner'
FIXTURE_VERSION={'16.15':160015,'18.7':180007}[os.environ.get('NEXUS_DISPOSABLE_PG_VERSION','16.15')]
CLINIC='clinic';RUN='fullflow-run-0001';GROUP=b'x'*32
DATA=HERE/'activation';ACL=DATA/'ACL_RLS_REVIEW_ONLY.sql'
TARGETS=('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events','public.trinity_test_booking_claim','public.nexus_family_cancel_confirmations','public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences','nexus_pilot_refresh_v1.operations')
def acknowledge():
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':raise PermissionError('Disposable acknowledgement required')
def validate(c,user='agent'):
    acknowledge()
    row=c.execute("SELECT current_database(),current_user,session_user,current_setting('server_version_num')::int").fetchone()
    if row!=('nexus_test',user,user,FIXTURE_VERSION):raise PermissionError('Wrong disposable identity/version')
    return row
def owner():return psycopg.connect(DSN,user=OWNER)
def runtime():return psycopg.connect(DSN,user=ROLE)
def ident(name):return sql.Identifier(*name.split('.'))
def insert(c,table,data):
    c.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(ident(table),sql.SQL(',').join(sql.Identifier(k) for k in data),sql.SQL(',').join(sql.Placeholder() for _ in data)),tuple(data.values()))

def baseline():
    record=json.loads((DATA/'BASELINE_ACL_FIXTURE.json').read_text())
    with owner() as c:
        validate(c,OWNER)
        c.execute('GRANT USAGE ON SCHEMA public,morpheus_changes_v1 TO nexus_pilot_runtime_v1')
        for table,privs in record['table'].items():
            if c.execute('SELECT to_regclass(%s)',(table,)).fetchone()[0] is not None and privs:
                c.execute(sql.SQL('GRANT {} ON {} TO {}').format(sql.SQL(','.join(privs)),ident(table),sql.Identifier(ROLE)))
        for name,privs in record['column'].items():
            table,column=name.rsplit('.',1)
            if c.execute('SELECT to_regclass(%s)',(table,)).fetchone()[0] is None:continue
            if not c.execute('SELECT 1 FROM pg_attribute WHERE attrelid=%s::regclass AND attname=%s AND attnum>0 AND NOT attisdropped',(table,column)).fetchone():continue
            for privilege in privs:c.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(privilege),sql.Identifier(column),ident(table),sql.Identifier(ROLE)))

def reset():
    acknowledge()
    with conn() as c:
        validate(c)
        for role in (OWNER,ROLE,'fixture_other_owner'):
            if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture-local-only' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(sql.Identifier(role)))
        c.execute('ALTER ROLE nexus_pilot_runtime_v1 NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE')
        c.execute('DROP SCHEMA IF EXISTS nexus_pilot_refresh_v1 CASCADE;DROP SCHEMA IF EXISTS morpheus_changes_v1 CASCADE;DROP SCHEMA IF EXISTS nexus_google_write_policy_v1 CASCADE;DROP SCHEMA public CASCADE;CREATE SCHEMA public AUTHORIZATION fixture_private_owner')
        c.execute('GRANT CREATE ON DATABASE nexus_test TO fixture_private_owner')
    definitions=[base.literal('family_contacts_pg.py','_SCHEMA')]
    definitions += [base.literal('family_pilot_pg.py',n) for n in ('_SESSION_SQL','_BOOKING_SQL','_EVENTS_SQL','_META_STATUS_SQL')]
    definitions += [BASE,base.literal('family_pilot_window.py','_AUDIT_DDL')]
    definitions += list(base.literal('family_pilot_receipts.py','_SCHEMA'))
    definitions += [base.literal('google_write_policy_pg.py','SCHEMA_SQL')]
    prerequisites=['sql/trinity_test_booking_claim.sql']+['nexus_integrado/sql/'+n+'.sql' for n in ('trinity_test_booking_claim_confirmed_v2','trinity_test_booking_claim_origin_release_v1','pilot_shared_create_occupancy_v3','morpheus_changes_base_extracted','morpheus_changes_occupancy_v2','family_confirmation_provenance_v1','family_calendar_write_v1','family_calendar_availability_v1','family_calendar_audit_outcomes_v1')]
    with owner() as c:
        validate(c,OWNER);c.commit();c.autocommit=True
        for q in definitions:c.execute(q)
        for name in prerequisites:c.execute((ROOT/name).read_text())
        manifest=json.loads((DATA/'STRUCTURAL_SQL_MANIFEST.json').read_text())
        assert len(manifest['scripts_in_order'])==6
        for entry in manifest['scripts_in_order']:
            raw=(ROOT/entry['path']).read_bytes()
            assert hashlib.sha256(raw).hexdigest()==entry['sha256'],entry['path']
            c.execute(raw.decode().replace('ROLLBACK;','COMMIT;'))
    baseline()

def rendered_acl(commit):
    text=ACL.read_text()
    substitutions={"'nexus_whatsapp_test_inbox'":"'nexus_test'","'nexus_whatsapp_test_inbox_user'":"'fixture_private_owner'","AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())":f"AND current_setting('server_version_num')::int={FIXTURE_VERSION}","AND :'approved_clinic_id'='nexus-piloto'":"AND :'approved_clinic_id'='clinic'"}
    for old,new in substitutions.items():
        assert old in text,old;text=text.replace(old,new)
    assert '\\quit' not in text
    assert text.rstrip().endswith('ROLLBACK;')
    if commit:
        index=text.rfind('ROLLBACK;');text=text[:index]+'COMMIT;'+text[index+len('ROLLBACK;'):]
    return text

def apply_acl(commit=True):
    acknowledge()
    with owner() as c:validate(c,OWNER)
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    # Fixed fake credentials only. No service file, external DSN or live TLS bypass.
    dsn=psycopg.conninfo.make_conninfo(DSN,user=OWNER)
    result=subprocess.run(['psql','-X','-q',dsn,'-v','ON_ERROR_STOP=1','-v','approved_clinic_id='+CLINIC,'-v','approved_run_id='+RUN,'-v','approved_group_hex='+GROUP.hex()],input=rendered_acl(commit),text=True,capture_output=True,env=env,timeout=35)
    return result

def catalog():
    with owner() as c:
        rows=c.execute("SELECT n.nspname,c.relname,c.relowner::regrole::text,c.relrowsecurity,c.relforcerowsecurity,c.relacl::text FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1') AND c.relkind='r' ORDER BY 1,2").fetchall()
        columns=c.execute("SELECT n.nspname,c.relname,a.attname,a.attacl::text FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1') AND a.attnum>0 AND NOT a.attisdropped ORDER BY 1,2,3").fetchall()
        policies=c.execute("SELECT schemaname,tablename,policyname,roles,cmd,qual,with_check FROM pg_policies ORDER BY 1,2,3").fetchall()
        roles=c.execute("SELECT rolname,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname IN ('nexus_pilot_runtime_v1','fixture_private_owner') ORDER BY rolname").fetchall()
        return rows,columns,policies,roles

def scope_seed(opens=None,closes=None):
    with owner() as c:
        now=c.execute('SELECT clock_timestamp()').fetchone()[0]
        if opens is None:opens=closes-timedelta(hours=2) if closes else now-timedelta(seconds=10)
        if closes is None:closes=opens+timedelta(hours=2)
        for clinic,run in ((CLINIC,RUN),(CLINIC,'other-run'),('foreign-clinic','foreign-run')):
            insert(c,'public.nexus_family_pilot_window_history',dict(run_id=run,clinic_id=clinic,opens_at=opens,closes_at=closes,duration_seconds=7200,source_created_at=now,previous_run_id=None,actor_id='fixture',approval_id='fixture',reason='isolated test',recorded_at=now))
        insert(c,'public.nexus_family_pilot_window',dict(clinic_id=CLINIC,opens_at=opens,closes_at=closes,duration_seconds=7200,active_run_id=RUN))
        for group,clinic,run in ((GROUP,CLINIC,RUN),(b'y'*32,CLINIC,RUN),(b'z'*32,'foreign-clinic','foreign-run')):
            insert(c,'nexus_pilot_refresh_v1.fences',dict(group_id=group,clinic_id=clinic,run_id=run,generation=1,state='RUNNING',authority_until=closes,read_refresh_authorized=True,write_refresh_authorized=True,refresh_ready_until=now+timedelta(seconds=30)))
        return now,opens,closes

def lease(group=GROUP,operation='a'*64,generation=1):
    with runtime() as c:return c.execute("INSERT INTO nexus_pilot_refresh_v1.operations(group_id,operation_id,generation,kind,started_at) VALUES(%s,%s,%s,'worker',clock_timestamp())",(group,operation,generation)).rowcount

def gate():
    return PostgresPilotRefreshFence(connect=runtime,group_id=GROUP,clinic_id=CLINIC,run_id=RUN,principal=ROLE,enabled=True)

def wait_condition(query,timeout=10):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        with owner() as c:
            if c.execute(query).fetchone()==(True,):return
        time.sleep(.02)
    raise AssertionError('Fixture clock condition not reached')

class ActivationACLPG(unittest.TestCase):
    def setUp(self):reset()
    def activate(self):
        result=apply_acl();self.assertEqual(result.returncode,0,result.stderr)
        with owner() as c:self.assertEqual(c.execute("SELECT count(*) FROM pg_class WHERE relrowsecurity AND relnamespace IN ('public'::regnamespace,'morpheus_changes_v1'::regnamespace,'nexus_pilot_refresh_v1'::regnamespace)").fetchone(),(8,))
    def flow(self,cls=base.Case):
        case=cls();case.seed();case.engine.provider.connect=runtime
        with patch.object(base,'connect',side_effect=runtime):
            case.confirm();self.assertEqual(case.run(),base.m.CancelProgress('applied',True,True))
        return case
    def test_01_six_structural_ddl_and_actual_acl_cancel_reschedule(self):
        for i,cls in enumerate((base.Case,move.Case)):
            with self.subTest(operation=cls.__module__):
                if i:reset()
                self.activate();case=self.flow(cls)
                self.assertEqual(case.http,['GET','DELETE' if cls is base.Case else 'PATCH'])
                with runtime() as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM morpheus_changes_v1.applied_events').fetchone(),(1,))
                    self.assertFalse(c.execute("SELECT has_table_privilege(current_user,'morpheus_changes_v1.applied_events','UPDATE') OR has_any_column_privilege(current_user,'morpheus_changes_v1.applied_events','UPDATE')").fetchone()[0])
    def test_02_cross_clinic_reads_and_writes_denied(self):
        self.activate();self.flow()
        with owner() as c:
            for table,cliniccol in [('morpheus_changes_v1.bookings','clinic'),('morpheus_changes_v1.operations','clinic'),('morpheus_changes_v1.applied_events','clinic'),('public.trinity_test_booking_claim','clinic_id')]:
                row=c.cursor(row_factory=dict_row).execute('SELECT * FROM '+table).fetchone();row=dict(row);row[cliniccol]='foreign-clinic'
                if 'booking' in row:row['booking']='foreign-booking'
                if 'booking_id' in row:row['booking_id']='foreign-booking'
                if 'operation_id' in row:row['operation_id']='f'*64
                insert(c,table,row)
        tables=[('morpheus_changes_v1.bookings','clinic'),('morpheus_changes_v1.operations','clinic'),('morpheus_changes_v1.applied_events','clinic'),('public.trinity_test_booking_claim','clinic_id')]
        with owner() as c:
            for table,col in tables:
                self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone(),(2,))
        joined='''SELECT b.clinic,o.clinic,a.clinic,t.clinic_id FROM morpheus_changes_v1.bookings b
            JOIN morpheus_changes_v1.operations o ON o.clinic=b.clinic AND o.booking=b.booking
            JOIN morpheus_changes_v1.applied_events a ON a.clinic=o.clinic AND a.operation_id=o.operation_id
            JOIN public.trinity_test_booking_claim t ON t.clinic_id=b.clinic AND t.booking_id=b.booking'''
        with owner() as c:
            self.assertEqual(set(c.execute(joined).fetchall()),{(CLINIC,)*4,('foreign-clinic',)*4})
        with runtime() as c:
            self.assertEqual(c.execute(joined).fetchall(),[(CLINIC,)*4])
            for table,col in tables:
                with self.subTest(read_table=table):
                    self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone(),(1,))
                    self.assertEqual(c.execute('SELECT '+col+' FROM '+table+' WHERE '+col+"='foreign-clinic'").fetchall(),[])
                    self.assertEqual(c.execute('SELECT DISTINCT '+col+' FROM '+table+' WHERE '+col+"='foreign-clinic' OR TRUE").fetchall(),[(CLINIC,)])
            for table,col,field in [('morpheus_changes_v1.bookings','clinic','active'),('morpheus_changes_v1.operations','clinic','state'),('public.trinity_test_booking_claim','clinic_id','occupancy_state')]:
                self.assertEqual(c.execute('UPDATE '+table+' SET '+field+'='+field+' WHERE '+col+"='foreign-clinic' RETURNING "+col).fetchall(),[])
                self.assertEqual(c.execute('UPDATE '+table+' SET '+field+'='+field+' WHERE '+col+'=%s RETURNING '+col,(CLINIC,)).fetchall(),[(CLINIC,)])
        # Every INSERT-capable target must reject a foreign row before RETURNING.
        for table,col in tables:
            with owner() as c:
                values=dict(c.cursor(row_factory=dict_row).execute('SELECT * FROM '+table+' WHERE '+col+"='foreign-clinic'").fetchone())
                grant_columns=[r[0] for r in c.execute('SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped AND has_column_privilege(%s,attrelid,attnum,\'INSERT\') ORDER BY attnum',(table,ROLE)).fetchall()]
            self.assertTrue(grant_columns)
            values={k:values[k] for k in grant_columns}
            if 'booking' in values:values['booking']='foreign-returning'
            if 'booking_id' in values:values['booking_id']='foreign-returning'
            if 'operation_id' in values:values['operation_id']='e'*64
            with self.subTest(returning_table=table),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:
                    c.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) RETURNING {}').format(ident(table),sql.SQL(',').join(sql.Identifier(k) for k in values),sql.SQL(',').join(sql.Placeholder() for _ in values),sql.Identifier(col)),tuple(values.values()))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),runtime() as c:
            c.execute('UPDATE morpheus_changes_v1.applied_events SET revision=revision RETURNING clinic')
        with owner() as c:foreign=dict(c.cursor(row_factory=dict_row).execute("SELECT * FROM morpheus_changes_v1.bookings WHERE clinic='foreign-clinic'").fetchone())
        columns=re.search(r'GRANT INSERT \(([^)]+)\) ON morpheus_changes_v1.bookings',ACL.read_text()).group(1).split(',')
        foreign={k:foreign[k] for k in columns};foreign['booking']='foreign-new'
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with runtime() as c:insert(c,'morpheus_changes_v1.bookings',foreign)
    def test_03_cross_run_group_history_confirmation_and_leases(self):
        self.activate();scope_seed()
        with runtime() as c:
            self.assertEqual(c.execute('SELECT run_id FROM nexus_family_pilot_window_history').fetchall(),[(RUN,)])
            self.assertEqual(c.execute('SELECT group_id FROM nexus_pilot_refresh_v1.fences').fetchall(),[(GROUP,)])
        for group,generation in ((b'y'*32,1),(b'z'*32,1),(GROUP,2)):
            with self.subTest(group=group,generation=generation),self.assertRaises(psycopg.errors.InsufficientPrivilege):lease(group=group,generation=generation)
        with owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.fences SET run_id='other-run' WHERE group_id=%s",(GROUP,))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):lease()
        with owner() as c:
            c.execute('UPDATE nexus_pilot_refresh_v1.fences SET run_id=%s WHERE group_id=%s',(RUN,GROUP))
            insert(c,'nexus_family_pilot_events',dict(clinic_id=CLINIC,event_digest='b'*64,sender_digest='c'*64,reply_text='',delivery_state='none'))
        def confirmation(clinic,run):return dict(clinic_id=clinic,contact_digest='c'*64,challenge='d'*32,snapshot_json=json.dumps({'run':{'run_id':run}}),requested_event='b'*64,expires_at=scope_now()+timedelta(minutes=1))
        for clinic,run in ((CLINIC,'other-run'),('foreign-clinic',RUN)):
            with self.subTest(clinic=clinic,run=run),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:insert(c,'nexus_family_cancel_confirmations',confirmation(clinic,run))
        with runtime() as c:insert(c,'nexus_family_cancel_confirmations',confirmation(CLINIC,RUN))
        with gate().operation(kind='worker') as generation:self.assertEqual(generation,1)
        with runtime() as c:self.assertEqual(c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone(),(0,))
    def test_04_real_non_super_owner_bypass_private_custody_receipt_no_update(self):
        self.activate();scope_seed()
        with owner() as c:
            self.assertEqual(c.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone(),(False,False))
            self.assertEqual(c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.fences').fetchone(),(3,))
            w=object.__new__(concrete_wiring.PrivateRuntimeWiring);w.code_hash=concrete_wiring.implementation_digest();w.kwargs={'user':OWNER};w._custody(c.cursor())
        for query in ('SELECT * FROM nexus_pilot_refresh_v1.private_approvals','UPDATE morpheus_changes_v1.applied_events SET revision=revision','TRUNCATE morpheus_changes_v1.applied_events',"UPDATE nexus_pilot_refresh_v1.fences SET state='RUNNING'"):
            with self.subTest(query=query),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:c.execute(query)
        with runtime() as c:
            with self.assertRaises(PermissionError):w._custody(c.cursor())
    def test_05_unsafe_preexisting_acl_policy_owner_and_role_abort_without_revoke(self):
        attacks=("GRANT UPDATE ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1", "GRANT SELECT(execution_claim_nonce) ON nexus_pilot_refresh_v1.private_approvals TO nexus_pilot_runtime_v1", "CREATE POLICY preexisting ON morpheus_changes_v1.bookings FOR SELECT USING(true)", "ALTER TABLE morpheus_changes_v1.bookings OWNER TO fixture_other_owner", "ALTER ROLE nexus_pilot_runtime_v1 BYPASSRLS")
        for i,attack in enumerate(attacks):
            with self.subTest(attack=attack):
                if i:reset()
                with conn() as c:c.execute(attack)
                before=catalog();result=apply_acl();self.assertNotEqual(result.returncode,0)
                self.assertEqual(catalog(),before)
    def test_06_preparation_15_minute_boundary_actual_clock(self):
        self.activate();now=scope_now();scope_seed(opens=now+timedelta(minutes=15,seconds=4))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):lease()
        wait_condition("SELECT clock_timestamp()>=opens_at-interval '15 minutes' FROM nexus_family_pilot_window")
        with gate().operation(kind='worker') as generation:self.assertEqual(generation,1)
        with owner() as c:self.assertTrue(c.execute('SELECT clock_timestamp()<opens_at FROM nexus_family_pilot_window').fetchone()[0])
    def test_07_close_blocks_insert_but_private_drain_completion_can_delete(self):
        self.activate();scope_seed(closes=scope_now()+timedelta(seconds=4))
        with gate().operation(kind='worker'):
            with owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='DRAINING',owner_nonce=%s,maintenance_until=clock_timestamp()+interval '30 seconds' WHERE group_id=%s",('e'*64,GROUP))
            wait_condition('SELECT clock_timestamp()>=closes_at FROM nexus_family_pilot_window')
            with runtime() as c:self.assertEqual(c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone(),(1,))
        with runtime() as c:self.assertEqual(c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone(),(0,))
        with owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='RUNNING',owner_nonce=NULL,maintenance_until=NULL WHERE group_id=%s",(GROUP,))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):lease(operation='b'*64)
    def test_08_review_default_rollback_retains_exact_catalog(self):
        before=catalog();result=apply_acl(commit=False);self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(catalog(),before)

def scope_now():
    with owner() as c:return c.execute('SELECT clock_timestamp()').fetchone()[0]
if __name__=='__main__':
    acknowledge()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ActivationACLPG)
    if suite.countTestCases()!=8:raise SystemExit('Expected exactly eight activation ACL cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
