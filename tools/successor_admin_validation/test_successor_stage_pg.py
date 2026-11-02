"""Prepared full successor-stage PG harness; NEVER EXECUTED during preparation.

Opt-in disposable PG16.15 only. Reuses the finite fixture's destructive bootstrap
and synthetic owner/approver roles INSIDE the fixed local test database. Bootstrap
commits are intentional; each stage attempt rolls back. No production helper edit,
provider/CI invocation, operational approval, or genuine external archive receipt.
Source-map/digest pins are checked before bootstrap. TargetCursor substitutes ONLY
local database/TLS transport; real SQL identity/custody/crypto/RLS remain checked.
The synthetic config fixture is adjusted to four slots and actual lineage 1->2->3.
Run only under separately authorized disposable execution, never production.
Portable checkout mode: NEXUS_SUCCESSOR_SOURCE_ROOT=/absolute/checkout62 uses
ONLY that checkout's runtime, private_maintenance, tools/twohour_pg_validation,
and SQL. Without it the preparation workstation's local overlays are assembled.
All 18 RLS pins are SYNTHETIC deparse hashes from the fixture's real policies;
policy names/commands/role/custody shapes are checked against reviewed templates.
They are not production policy evidence. Synthetic receipt flags are test inputs,
not a claim of actual external archival retention.
Portable mode needs the existing finite/ACL fixture files and manifests present;
missing files fail before reset, never fall back to workstation paths.
"""
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SHARED = Path('/workspace/shared')
REVIEW = SHARED / 'nexus-twohour-review'
PINNED = HERE / 'exact-runtime-62'
LEGACY = SHARED / 'nexus-consent-only-20261102/base/tools/twohour_pg_validation'
FINAL = REVIEW / 'activation-final/publication/staging/tools/twohour_pg_validation'
ACL = REVIEW / 'acl-publication/staging/tools/twohour_pg_validation'
HELPER_SHA = '45e4f8d6840f09ea4de36ca6a6b0d78171456f4f706e4ba2369e22e7001c8463'
DIGEST = 'f712fd84d5c47c5c2f1410e14aa8078bd9b2d31cf5cf702591d1ea2d095057c1'
NEW_RUN = 'prep-' + 'b' * 32


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def guarded_dsn():
    # Same fixed marker + host/port/db/agent guard as test_rollover_pg, without
    # importing any other test suite. This parser does not establish a connection.
    from psycopg.conninfo import conninfo_to_dict
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG') != 'fictitious-local-service-only':
        raise PermissionError('Disposable opt-in required')
    value = os.environ['NEXUS_ROLLOVER_TEST_DSN']
    p = conninfo_to_dict(value)
    if (p.get('host') != '127.0.0.1' or p.get('port') != '55449'
            or p.get('dbname') != 'nexus_test' or p.get('user') != 'agent'
            or p.get('hostaddr') or p.get('service')):
        raise PermissionError('Only fixed local disposable database')
    return value


def assemble_source(destination):
    """Local files only. Never import/start legacy reset while assembling."""
    if digest(HERE / 'rollover.py') != HELPER_SHA:
        raise PermissionError('Successor helper changed')
    source_map = json.loads((HERE / 'source-map.json').read_text())
    configured = os.environ.get('NEXUS_SUCCESSOR_SOURCE_ROOT')
    source = Path(configured) if configured else PINNED
    if not source.is_absolute() or not source.is_dir():
        raise PermissionError('Absolute existing source checkout required')
    for prefix, directory in (('private', 'private_maintenance'),
                              ('runtime', 'nexus_integrado/nexus_adaptacao')):
        actual = {prefix + '/' + p.relative_to(source / directory).as_posix(): digest(p)
                  for p in (source / directory).rglob('*.py')
                  if not p.name.startswith('test_') and '__pycache__' not in p.parts}
        expected = {k: v for k, v in source_map.items() if k.startswith(prefix + '/')}
        if actual != expected:
            raise PermissionError('Exact runtime source map mismatch: ' + prefix)
        shutil.copytree(source / directory, destination / directory, ignore=shutil.ignore_patterns('__pycache__'))
    target = destination / 'tools/twohour_pg_validation'
    if configured:
        # Portable mode is deliberately self-contained: never read /workspace/shared.
        shutil.copytree(source / 'tools/twohour_pg_validation', target,
                        ignore=shutil.ignore_patterns('__pycache__'))
        for sub in ('sql', 'nexus_integrado/sql'):
            shutil.copytree(source / sub, destination / sub, dirs_exist_ok=True)
    else:
        shutil.copytree(LEGACY, target, ignore=shutil.ignore_patterns('__pycache__'))
        # Use reviewed complete fixture overlays, not legacy helper variants.
        shutil.copytree(ACL, target, dirs_exist_ok=True)
        shutil.copytree(FINAL, target, dirs_exist_ok=True)
        for root in (REVIEW / 'canonical-ca2-prerequisites', REVIEW / 'worker-local'):
            for sub in ('sql', 'nexus_integrado/sql', 'private_maintenance'):
                if (root / sub).exists():
                    for src in (root / sub).glob('*.sql'):
                        dst = destination / sub / src.name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
        for src in (SHARED / 'nexus-pg-validation/final-activation-staging/sql').glob('*.sql'):
            shutil.copy2(src, destination / 'nexus_integrado/sql' / src.name)
    # Verify required reviewed SQL before a destructive reset can be imported.
    structural = json.loads((target / 'activation/STRUCTURAL_SQL_MANIFEST.json').read_text())
    for entry in structural['scripts_in_order']:
        if digest(destination / entry['path']) != entry['sha256']:
            raise PermissionError('Structural SQL pin mismatch: ' + entry['path'])
    manifest = json.loads((target / 'final_activation_pg_manifest.json').read_text())
    # Runtime UI intentionally differs: pin62, not historical config UI. All
    # fixture files and config SQL remain pinned to the existing finite manifest.
    for name, expected in manifest['required_sha256'].items():
        if name.startswith('nexus_integrado/nexus_adaptacao/'):
            continue
        if digest(destination / name) != expected:
            raise PermissionError('Finite fixture pin mismatch: ' + name)
    return target


class RecordingCursor:
    """Execute every stage query for real; optionally delay final DB clock read.

    Deadline hook uses SELECT pg_sleep and real clock_timestamp, not a fake result.
    It fires only after all 7 ALTERs AND the post-ALTER policy readback.
    """
    def __init__(self, cursor, policy_sql, deadline=None):
        self.raw = cursor
        self.policy_sql = policy_sql
        self.deadline = deadline
        self.alters = 0
        self.policy_readback = False
        self.final_clock_seen = False

    def __getattr__(self, key):
        return getattr(self.raw, key)

    def execute(self, query, args=None):
        if isinstance(query, str):
            if query.startswith('ALTER POLICY '):
                self.alters += 1
            if query == 'SELECT clock_timestamp()' and self.policy_readback:
                self.final_clock_seen = True
                if self.deadline is not None:
                    self.raw.execute('SELECT pg_sleep(GREATEST(0, EXTRACT(EPOCH FROM (%s::timestamptz-clock_timestamp()))) + 0.03)', (self.deadline,))
                    self.raw.fetchone()
        self.raw.execute(query, args)
        if query == self.policy_sql and self.alters == 7:
            self.policy_readback = True
        return self


class SuccessorStagePG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # No socket until BOTH opt-in and fixed DSN gate have passed.
        cls.dsn = guarded_dsn()
        # Explicit conninfo alone does not suppress PGHOSTADDR/PGSERVICEFILE
        # environment fallbacks. Remove every libpq PG* override for this suite.
        clean_env = {k:v for k,v in os.environ.items() if not k.startswith('PG')}
        env_guard = patch.dict(os.environ, clean_env, clear=True)
        env_guard.start(); cls.addClassCleanup(env_guard.stop)
        cls.tmp = tempfile.TemporaryDirectory(prefix='successor-fullstage-')
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        fixture_dir = assemble_source(root)
        oldpath = sys.path[:]
        cls.addClassCleanup(lambda: sys.path.__setitem__(slice(None), oldpath))
        sys.path[:0] = [str(fixture_dir), str(root / 'nexus_integrado'),
                       str(root / 'private_maintenance'), str(root / 'private_maintenance/supplied')]
        import psycopg
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        real_connect = psycopg.connect

        def local_connect(conninfo='', **kwargs):
            guarded_dsn()  # Recheck marker on every connector, including reset.
            p = conninfo_to_dict(make_conninfo(conninfo, **kwargs))
            if (p.get('host') != '127.0.0.1' or p.get('port') != '55449'
                    or p.get('dbname') != 'nexus_test' or p.get('service')
                    or p.get('hostaddr') not in (None, '127.0.0.1')
                    or p.get('user') not in ('agent', 'fixture_private_owner',
                                             'nexus_pilot_runtime_v1', 'nexus_pilot_config_approver_v1')):
                raise PermissionError('Fixture connector target escape')
            return real_connect(conninfo, **kwargs)

        guard = patch.object(psycopg, 'connect', local_connect)
        guard.start(); cls.addClassCleanup(guard.stop)
        import concrete_wiring
        if concrete_wiring.implementation_digest() != DIGEST:
            raise PermissionError('Runtime62 implementation digest mismatch')
        import rollover as r
        import final_activation_fixture as legacy
        import test_activation_acl_pg as acl
        import test_real_pg as real
        cls.r, cls.legacy = r, legacy
        # Legacy seed_pin changes these module attributes. Restore them even
        # when setup fails, so unrelated tests cannot inherit fixture-only pins.
        for module, names in ((r.recovery, ('__file__', 'POLICY_PIN_SHA', 'IMPLEMENTATION_SHA')),
                              (r.f, ('DIGEST',))):
            for name in names:
                old = getattr(module, name)
                cls.addClassCleanup(setattr, module, name, old)
        # All legacy DB handles use the guarded caller's fixed agent DSN; owner
        # overrides are explicit synthetic fixture roles, never production roles.
        for module in (real, acl, legacy):
            p = patch.object(module, 'DSN', cls.dsn); p.start(); cls.addClassCleanup(p.stop)
        # Original verify_manifest expects historical UI; replacement verifies
        # exact pin62 digest plus fixture/SQL pins already checked by assembler.
        def verify_fixture():
            guarded_dsn()
            if concrete_wiring.implementation_digest() != DIGEST:
                raise PermissionError('Runtime62 source drift')
        p = patch.object(legacy, 'verify_manifest', verify_fixture)
        p.start(); cls.addClassCleanup(p.stop)
        # Preserve the current successor helper's actual modules and source_check.
        def load_current(name, path):
            if name == 'finite_authorities': return r.f
            if name == 'recover': return r.recovery
            raise PermissionError('Unexpected fixture helper import')
        p = patch.object(legacy, 'load_source', load_current)
        p.start(); cls.addClassCleanup(p.stop)
        for module in (r, r.f, r.recovery):
            p = patch.object(module, 'OWNER', legacy.OWNER)
            p.start(); cls.addClassCleanup(p.stop)

    def setUp(self):
        from final_config_fixture import ui
        # Normalize only the synthetic fixture proposal; real parser/API/AEAD
        # remain unchanged and validate all four fictitious slots.
        original_proposal = ui.proposal_content
        def normalize_fixture(raw):
            data = json.loads(raw)
            if len(data['slot_starts']) == 3:
                last = datetime.fromisoformat(data['slot_starts'][-1])
                data['slot_starts'].append((last+timedelta(minutes=20)).isoformat())
            return original_proposal(json.dumps(data))
        with patch.object(ui, 'proposal_content', normalize_fixture):
            self.fixture = self.legacy.Fixture(self)
        from test_final_activation_pg import apply_replacement_acl
        apply_replacement_acl()
        self.fixture.prepare_packet()
        self.seed_successor()

    def seed_successor(self):
        r, f, legacy = self.r, self.fixture, self.legacy
        from test_activation_acl_pg import insert
        current = f.config.api.load_current(f.config.request, service_id='consulta-piloto',
                    professional_id=f.fields['professional_id'], unit_id=f.fields['unit_id'])
        self.assertEqual(current.revision, 2)
        third = f.config.api.approve(f.config.request, f.config.content, expected_current_revision=2)
        self.assertEqual((third.revision, third.supersedes_revision), (3, 2))
        now = f.now
        opens, closes = now-timedelta(hours=3), now-timedelta(hours=1)
        until = closes+timedelta(seconds=90)
        scope = {**f.scope_fields, 'source_ref': current.source_ref,
                 'config_revision': 2, 'config_digest': current.config_digest, 'max_age_seconds': 60}
        with legacy.owner() as c:
            c.execute("UPDATE nexus_operator_pilot_scope_v1.scopes SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s",
                      (*f.store._seal('operator-pilot-scope-v1', f.ids['scope'], scope), f.ids['scope']))
            insert(c,'public.nexus_family_pilot_window_history', dict(run_id=legacy.RUN,clinic_id=legacy.CLINIC,
                   opens_at=opens,closes_at=closes,duration_seconds=7200,source_created_at=opens,
                   previous_run_id=None,actor_id='fixture',approval_id='fixture-old',reason='synthetic old run',recorded_at=opens))
            # Existing FK requires immutable historical evidence before active pointer.
            c.execute('UPDATE public.nexus_family_pilot_window SET opens_at=%s,closes_at=%s,duration_seconds=7200,active_run_id=%s', (opens,closes,legacy.RUN))
            insert(c,'nexus_pilot_refresh_v1.fences',dict(group_id=f.group,clinic_id=legacy.CLINIC,
                   run_id=legacy.RUN,generation=7,state='RUNNING',authority_until=until,
                   read_refresh_authorized=True,write_refresh_authorized=True,custodian_nonce='d'*64))
            pre = r.f.capture(c.cursor(), f.ids)
            insert(c,'nexus_pilot_refresh_v1.private_approvals',dict(group_id=f.group,run_id=legacy.RUN,
                   custodian_nonce='d'*64,reference='fixture-old-approval',policy_binding_hash=f.ids['write'],
                   read_binding_hash=f.group,write_binding_hash=f.vault._binding_fields(f.common.binding_fields(f.fields)),
                   valid_from=opens-timedelta(minutes=1),approved_until=closes,run_opens_at=opens,run_closes_at=closes,
                   read_authorized=True,write_authorized=True,revoked=False,source_ref=current.source_ref,
                   config_revision=2,config_digest=current.config_digest,approved_by='fixture',code_hash=r.DIGEST,
                   deployment_ref='fixture',minimum_policy_revision=pre['write'][0],scope_revision=pre['scope'][0],
                   policy_ref='fixture-existing-policy',consent_ref='fixture-existing-consent',authority_valid_until=until,
                   execution_claim_nonce='e'*64,execution_claimed_at=opens))
            for i, role in enumerate(('PAI','ESPOSA','MAE','IRMA')):
                insert(c,'public.nexus_family_pilot_contacts',dict(clinic_id=legacy.CLINIC,role=role,
                       contact_digest=hashlib.sha256(('synthetic-'+str(i)).encode()).hexdigest(),consent_confirmed=True))
            fence, approvals, history = r.read_old_metadata(c.cursor(), f.group, legacy.CLINIC)
            policies = r.read_policies(c.cursor())
        p = copy.deepcopy(f.packet)
        p['config'] = dict(source_ref=third.source_ref,revision=3,previous_revision=2,digest=third.config_digest)
        p['preimages'] = {k:r.f.sha(v) for k,v in pre.items()}
        self.packet = dict(finite=p,old_run=legacy.RUN,new_run=NEW_RUN,old_fence=fence,
               old_approvals_sha256=r.f.sha(approvals),old_history_sha256=r.f.sha(history),
               old_policies_sha256=r.f.sha(policies),scope_config_preimage=dict(source_ref=current.source_ref,
               revision=2,digest=current.config_digest),external_evidence='')
        self.bind_synthetic_receipt()
        self.before = self.snapshot()

    def bind_synthetic_receipt(self):
        r = self.r
        sha = r.f.sha(r.archive_bundle(self.packet))
        self.receipt = dict(archive_sha256=sha,readback_sha256=sha,persisted_outside_worker=True,
             reference='SYNTHETIC-FIXTURE-NOT-EXTERNAL-RETENTION',verified_by='synthetic-fixture',
             verified_at=datetime.now(timezone.utc).isoformat(),approved_snapshot_retention=True,
             sole_executor=True,other_writers_excluded=True)
        self.packet['external_evidence'] = r.f.sha(self.receipt)

    def snapshot(self, c=None):
        if c is None:
            with self.legacy.owner() as conn: return self.snapshot(conn)
        r, f = self.r, self.fixture
        fence, approvals, history = r.read_old_metadata(c.cursor(),f.group,self.legacy.CLINIC)
        return dict(fence=fence, approvals=approvals, history=history, policies=r.read_policies(c.cursor()),
                    authorities=r.f.capture(c.cursor(),f.ids),
                    configs=c.execute('SELECT to_jsonb(t) FROM nexus_approved_service_config_v1.revisions t ORDER BY revision').fetchall(),
                    heads=c.execute('SELECT to_jsonb(t) FROM nexus_approved_service_config_v1.heads t ORDER BY binding_hash').fetchall())

    def stage(self, c, deadline=None):
        cursor = RecordingCursor(self.legacy.TargetCursor(c.cursor()), self.r.recovery.POLICY_SQL, deadline)
        self.cursor = cursor
        return self.r.stage(cursor,self.fixture.env,self.packet,self.receipt)

    def test_full_stage_AEAD_config_2_to_3_preserves_all_old_claims_history(self):
        r, f = self.r, self.fixture
        with self.legacy.owner() as c:
            self.addCleanup(c.close)
            try:
                result = self.stage(c)
                after = self.snapshot(c)
                self.assertEqual(self.cursor.alters,7)
                self.assertTrue(self.cursor.policy_readback and self.cursor.final_clock_seen)
                self.assertFalse(result['provider_called']); self.assertFalse(result['ready'])
                self.assertEqual(after['fence'],r.planned_fence(self.packet))
                self.assertEqual(after['fence']['generation'],8)
                self.assertEqual([a for a in after['approvals'] if a['run_id']!=NEW_RUN],self.before['approvals'])
                self.assertEqual([h for h in after['history'] if h['run_id']!=NEW_RUN],self.before['history'])
                self.assertEqual(len(after['approvals']),len(self.before['approvals'])+1)
                self.assertEqual(len(after['history']),len(self.before['history'])+1)
                fresh = [a for a in after['approvals'] if a['run_id']==NEW_RUN][0]
                self.assertIsNone(fresh['execution_claim_nonce']);self.assertIsNone(fresh['execution_claimed_at'])
                self.assertEqual(after['policies'],r.successor_policies(self.before['policies'],self.legacy.RUN,NEW_RUN))
                self.assertEqual(sum(a!=b for a,b in zip(after['policies'],self.before['policies'])),7)
                self.assertEqual(len(after['policies']),18)
                self.assertEqual((after['configs'],after['heads']),(self.before['configs'],self.before['heads']))
                scope=f.store._open('operator-pilot-scope-v1',f.ids['scope'],after['authorities']['scope'][4:])
                self.assertEqual((scope['config_revision'],scope['config_digest']),(3,self.packet['finite']['config']['digest']))
            finally: c.rollback()
        self.assertEqual(self.snapshot(),self.before)

    def test_final_deadline_after_seven_real_ALTER_rolls_back_everything(self):
        with self.legacy.owner() as c:
            now=c.execute('SELECT clock_timestamp()').fetchone()[0]
            deadline=now+timedelta(seconds=8)
            self.packet['finite']['approval_expires_at']=deadline.isoformat()
            self.bind_synthetic_receipt()
            try:
                with self.assertRaises(PermissionError): self.stage(c,deadline)
                self.assertEqual(self.cursor.alters,7)
                self.assertTrue(self.cursor.policy_readback and self.cursor.final_clock_seen)
                self.assertGreaterEqual(c.execute('SELECT clock_timestamp()').fetchone()[0],deadline)
            finally: c.rollback()
        self.assertEqual(self.snapshot(),self.before)

    def test_real_late_SQL_failure_rolls_back_stage(self):
        import psycopg
        with self.legacy.owner() as c:
            # Trigger is local to this uncommitted attempt, after fixture snapshot.
            c.execute("CREATE FUNCTION nexus_pilot_refresh_v1.fixture_late_failure() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'synthetic late successor fault'; END;$$; CREATE TRIGGER fixture_late_failure BEFORE INSERT ON nexus_pilot_refresh_v1.private_approvals FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.fixture_late_failure()")
            try:
                with self.assertRaises(psycopg.errors.RaiseException): self.stage(c)
            finally: c.rollback()
        self.assertEqual(self.snapshot(),self.before)


if __name__ == '__main__':
    guarded_dsn()
    unittest.main(verbosity=2)
