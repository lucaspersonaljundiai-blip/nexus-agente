"""Run pinned ACL cases using sanitized observed privileges in a new local cluster.

No connected database URI is accepted. Only fixed fictitious identities are used.
Provider requests remain the existing suite's simulated HTTP implementation.
"""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / 'tools/twohour_pg_validation/test_activation_acl_pg.py'
SUITE_HASH = '30d5c8d4d9c302ad9abacda7bc2d2407c25847afffaaa5736303e70c632084df'

def replay(acl, relations, supplement):
    from psycopg import sql
    with acl.owner() as connection:
        acl.validate(connection, acl.OWNER)
        for table, metadata in relations.items():
            if metadata is None or not connection.execute('SELECT to_regclass(%s)', (table,)).fetchone()[0]:
                continue
            if metadata['schema_usage']:
                connection.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(table.split('.')[0]), sql.Identifier(acl.ROLE)))
            for privilege, allowed in metadata['table'].items():
                if allowed:
                    connection.execute(sql.SQL('GRANT {} ON {} TO {}').format(sql.SQL(privilege), acl.ident(table), sql.Identifier(acl.ROLE)))
            for column, privileges in metadata['columns'].items():
                for privilege, allowed in privileges.items():
                    if allowed:
                        connection.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(privilege), sql.Identifier(column), acl.ident(table), sql.Identifier(acl.ROLE)))
        for table, columns in supplement.items():
            connection.execute(sql.SQL('GRANT SELECT ({}) ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(c) for c in columns), acl.ident(table), sql.Identifier(acl.ROLE)))

def child(supplement, proposal=None):
    if hashlib.sha256(SUITE.read_bytes()).hexdigest() != SUITE_HASH:
        raise PermissionError('Pinned current suite required')
    directory = SUITE.parent
    sys.path[:0] = [str(directory), str(ROOT/'nexus_integrado'), str(directory/'fullflow_fixture'), str(ROOT/'private_maintenance'), str(ROOT/'private_maintenance/supplied')]
    acl = importlib.import_module('test_activation_acl_pg')
    if proposal:
        source = proposal.read_text()
        def render(commit):
            text = source
            replacements = {"'nexus_whatsapp_inbox_teste'":"'nexus_test'", "'nexus_inbox_teste'":"'fixture_private_owner'", "AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())":f"AND current_setting('server_version_num')::int={acl.FIXTURE_VERSION}", "AND :'approved_clinic_id'='nexus-piloto'":"AND :'approved_clinic_id'='clinic'"}
            for old, new in replacements.items():
                if old not in text:
                    raise PermissionError('Missing exact fixture target guard')
                text = text.replace(old,new)
            if not text.rstrip().endswith('ROLLBACK;'):
                raise PermissionError('Default rollback required')
            if commit:
                index = text.rfind('ROLLBACK;')
                text = text[:index]+'COMMIT;'+text[index+len('ROLLBACK;'):]
            return text
        acl.rendered_acl = render
        def activate(case):
            result = acl.apply_acl()
            case.assertEqual(result.returncode,0,result.stderr)
            with acl.owner() as connection:
                case.assertEqual(connection.execute("SELECT count(*) FROM pg_class WHERE relrowsecurity AND relnamespace IN ('public'::regnamespace,'morpheus_changes_v1'::regnamespace,'nexus_pilot_refresh_v1'::regnamespace)").fetchone(),(10,))
        acl.ActivationACLPG.activate = activate
    receipt = json.loads((ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    relations = receipt['relations']
    with acl.conn() as connection:
        print('Disposable identity:', acl.validate(connection), flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(acl.ActivationACLPG)
    if proposal:
        class AdditionalClinicIsolation(unittest.TestCase):
            def setUp(self):
                acl.reset()
                activate(self)
            def check_table(self, table, data):
                from psycopg.errors import InsufficientPrivilege
                with acl.owner() as connection:
                    for clinic in ('clinic','foreign-clinic'):
                        acl.insert(connection,table,dict(data,clinic_id=clinic))
                with acl.runtime() as connection:
                    self.assertEqual(connection.execute('SELECT clinic_id FROM '+table).fetchall(),[('clinic',)])
                with self.assertRaises(InsufficientPrivilege), acl.runtime() as connection:
                    acl.insert(connection,table,dict(data,clinic_id='foreign-clinic',event_digest='new-event'))
                with acl.owner() as connection:
                    self.assertEqual(connection.execute('SELECT count(*) FROM '+table).fetchone(),(2,))
            def test_09_new_status_reads_and_inserts_are_clinic_scoped(self):
                self.check_table('public.nexus_family_pilot_meta_statuses',dict(event_digest='event',provider_state='sent'))
            def test_10_new_audit_reads_and_inserts_are_clinic_scoped(self):
                self.check_table('public.nexus_family_pilot_audit',dict(event_digest='event',role='patient',event_kind='patient',outcome='prompt'))
            def reject_final_mutation(self, mutation):
                acl.reset()
                before = acl.catalog()
                rendered = acl.rendered_acl(True)
                marker = '-- FINAL_CATALOG_GUARD:'
                self.assertEqual(rendered.count(marker),1)
                rendered = rendered.replace(marker,mutation+'\n'+marker,1)
                with patch.object(acl,'rendered_acl',return_value=rendered):
                    result = acl.apply_acl()
                self.assertNotEqual(result.returncode,0)
                self.assertIn('FINAL_CATALOG_GUARD_FAILED',result.stdout)
                self.assertEqual(acl.catalog(),before)
            def test_11_final_guard_rejects_supplementary_rls_disabled(self):
                self.reject_final_mutation('ALTER TABLE public.nexus_family_pilot_audit DISABLE ROW LEVEL SECURITY;')
            def test_12_final_guard_rejects_extra_column_grant(self):
                self.reject_final_mutation('GRANT UPDATE(event_digest) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1;')
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(AdditionalClinicIsolation))
    with patch.object(acl, 'baseline', lambda: replay(acl, relations, supplement)):
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    print('CURRENT_ACL_REHEARSAL_RESULT '+json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped),'supplement':supplement,'connected_database_changed':False}), flush=True)
    return 0 if result.wasSuccessful() else 1

PG_PROGRAMS = ('postgres', 'initdb', 'pg_ctl', 'createdb')


def verified_pg_programs(directory):
    """Accept only operator-selected, non-shared-writable PostgreSQL binaries."""
    directory = directory.resolve(strict=True)
    trusted_owners = {0, os.geteuid()}
    for parent in (directory, *directory.parents):
        meta = parent.stat()
        shared_write = bool(meta.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
        # A root-owned sticky ancestor (e.g. /tmp) protects entries owned by
        # the operator. Never permit shared writes in the binary directory.
        sticky_ancestor = (parent != directory and meta.st_uid == 0
                           and bool(meta.st_mode & stat.S_ISVTX))
        if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid not in trusted_owners
                or (shared_write and not sticky_ancestor)):
            raise PermissionError('Untrusted PostgreSQL binary directory')
    programs = {}
    for name in PG_PROGRAMS:
        executable = directory / name
        meta = executable.lstat()
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid not in trusted_owners
                or meta.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                or not os.access(executable, os.X_OK)):
            raise PermissionError('Untrusted PostgreSQL executable')
        programs[name] = str(executable)
    return programs


def disposable_child_environment(programs, directory, version):
    """Build an allowlisted child environment, never inherit ambient secrets."""
    if version not in ('16.15', '18.7'):
        raise PermissionError('Unreviewed disposable PostgreSQL version')
    directory = directory.resolve(strict=True)
    meta = directory.stat()
    if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.geteuid()
            or stat.S_IMODE(meta.st_mode) != stat.S_IRWXU):
        raise PermissionError('Private disposable working directory required')
    return {
        'PATH': str(Path(programs['postgres']).parent) + os.pathsep + os.defpath,
        'HOME': str(directory),
        'LANG': 'C.UTF-8',
        'NEXUS_ALLOW_DISPOSABLE_PG': 'fictitious-local-service-only',
        'NEXUS_DISPOSABLE_PG_VERSION': version,
    }


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--pg-bin', type=Path)
    parser.add_argument('--postgres-version', choices=('16.15','18.7'), default='16.15')
    parser.add_argument('--supplement', type=Path)
    parser.add_argument('--proposal', type=Path)
    parser.add_argument('--private-structure', action='store_true')
    parser.add_argument('--connected-rehearsal-bundle', action='store_true')
    parser.add_argument('--real-test-acl', action='store_true')
    parser.add_argument('--config-approver-structure', action='store_true')
    parser.add_argument('--config-approver-activation', action='store_true')
    parser.add_argument('--config-approver-renewal', action='store_true')
    parser.add_argument('--write-scope-renewal', action='store_true')
    parser.add_argument('--write-scope-integrated', action='store_true')
    parser.add_argument('--write-scope-reconciliation', action='store_true')
    parser.add_argument('--existing-write-refresh', action='store_true')
    parser.add_argument('--current-test-finite-custody', action='store_true')
    parser.add_argument('--current-test-media', action='store_true')
    parser.add_argument('--current-test-pair-refresh', action='store_true')
    parser.add_argument('--solo-consent', action='store_true')
    parser.add_argument('--short-custody-structure', action='store_true')
    parser.add_argument('--short-gate-process', action='store_true')
    parser.add_argument('--child', action='store_true')
    args = parser.parse_args()
    supplement = json.loads(args.supplement.read_text()) if args.supplement else {}
    if args.child:
        if args.current_test_media:
            from rehearse_current_test_media import run
            return run()
        if args.current_test_pair_refresh:
            from rehearse_current_test_pair_refresh import run
            return run()
        if args.current_test_finite_custody:
            from rehearse_current_test_finite_custody import run
            return run()
        if args.existing_write_refresh:
            from rehearse_existing_write_refresh import run
            return run()
        if args.write_scope_reconciliation:
            from rehearse_test_write_reconciliation import run
            return run()
        if args.config_approver_renewal:
            from rehearse_test_config_renewal import run
            return run()
        if args.short_gate_process:
            from rehearse_short_gate_process import run
            return run()
        if args.short_custody_structure:
            from rehearse_short_custody_structure import run
            return run()
        if args.solo_consent:
            from rehearse_solo_consent_pg import run
            return run()
        if args.write_scope_integrated:
            from rehearse_test_write_scope_integrated import run
            return run()
        if args.write_scope_renewal:
            from rehearse_test_write_scope import run
            return run()
        if args.config_approver_activation:
            from rehearse_test_config_activation import run
            return run()
        if args.config_approver_structure:
            from rehearse_config_approver_structure import run
            return run()
        if args.real_test_acl:
            from rehearse_real_test_acl import run
            return run()
        if args.connected_rehearsal_bundle:
            from rehearse_connected_rollback_bundle import run
            return run()
        if args.private_structure:
            from rehearse_private_approval_structure import run
            return run()
        return child(supplement, args.proposal)
    if args.pg_bin is None:
        parser.error('--pg-bin is required')
    if os.geteuid() == 0:
        raise PermissionError('Disposable PostgreSQL must run without root privileges')
    programs = verified_pg_programs(args.pg_bin)
    with tempfile.TemporaryDirectory(prefix='nexus-acl-disposable-') as name:
        directory = Path(name)
        env = disposable_child_environment(programs, directory, args.postgres_version)
        # Fix argv[0] to the selected tool name and bind the actual executable
        # to its separately verified absolute path. No PATH fallback at exec.
        version = subprocess.check_output(['postgres','--version'],
                                          executable=programs['postgres'],env=env,text=True,timeout=10).strip()
        if version != 'postgres (PostgreSQL) '+args.postgres_version:
            raise PermissionError('Exact selected disposable PostgreSQL version required')
        password = directory/'password'
        password.write_text('fixture-local-only\n')
        password.chmod(0o600)
        data = directory/'data'
        subprocess.run(['initdb','-D',str(data),'-U','agent','--auth=scram-sha-256','--pwfile='+str(password)],executable=programs['initdb'],env=env,check=True,capture_output=True,timeout=40)
        try:
            subprocess.run(['pg_ctl','-D',str(data),'-l',str(directory/'postgres.log'),'-o',"-h 127.0.0.1 -p 55449 -k '' -c max_connections=20 -c shared_buffers=32MB",'-w','start'],executable=programs['pg_ctl'],env=env,check=True,timeout=30)
            subprocess.run(['createdb','-h','127.0.0.1','-p','55449','-U','agent','nexus_test'],executable=programs['createdb'],env=dict(env,PGPASSWORD='fixture-local-only'),check=True,timeout=15)
            options = []
            if args.supplement:
                options += ['--supplement='+str(args.supplement.resolve(strict=True))]
            if args.proposal:
                options += ['--proposal='+str(args.proposal.resolve(strict=True))]
            if args.private_structure:
                options += ['--private-structure']
            if args.connected_rehearsal_bundle:
                options += ['--connected-rehearsal-bundle']
            if args.real_test_acl:
                options += ['--real-test-acl']
            if args.config_approver_structure:
                options += ['--config-approver-structure']
            if args.config_approver_activation:
                options += ['--config-approver-activation']
            if args.config_approver_renewal:
                options += ['--config-approver-renewal']
            if args.write_scope_renewal:
                options += ['--write-scope-renewal']
            if args.write_scope_integrated:
                options += ['--write-scope-integrated']
            if args.write_scope_reconciliation:
                options += ['--write-scope-reconciliation']
            if args.current_test_pair_refresh:
                options += ['--current-test-pair-refresh']
            if args.current_test_finite_custody:
                options += ['--current-test-finite-custody']
            if args.current_test_media:
                options += ['--current-test-media']
            if args.existing_write_refresh:
                options += ['--existing-write-refresh']
            if args.solo_consent:
                options += ['--solo-consent']
            if args.short_custody_structure:
                options += ['--short-custody-structure']
            if args.short_gate_process:
                options += ['--short-gate-process']
            # Use the current interpreter, not a command selected by CLI inputs.
            # Keep the interpreter's environment private and preserve virtualenv
            # discovery by giving argv[0] a fixed, trusted Python name.
            python = Path(sys.executable)
            if not python.is_absolute() or not python.is_file():
                raise PermissionError('Absolute Python interpreter required')
            if not (python.parent / 'python').exists() or not (python.parent / 'python').samefile(python):
                raise PermissionError('Expected current interpreter alias')
            child_env = dict(env, PATH=str(python.parent)+os.pathsep+env['PATH'])
            result = subprocess.run(['python',str(Path(__file__).resolve()),'--child',*options],
                                    executable=str(python),env=child_env,timeout=180)
            if result.returncode:
                for line in (directory/'postgres.log').read_text().splitlines():
                    if 'ERROR:' in line and 'permission denied' in line:
                        print('DISPOSABLE_PERMISSION_ERROR '+line.split('ERROR:',1)[1].strip(), flush=True)
        finally:
            if (data/'postmaster.pid').exists():
                subprocess.run(['pg_ctl','-D',str(data),'-m','fast','-w','stop'],executable=programs['pg_ctl'],env=env,check=True,timeout=30)
        print('DISPOSABLE_CLUSTER_STOPPED_AND_REMOVED_ON_EXIT', flush=True)
    return result.returncode

if __name__ == '__main__':
    raise SystemExit(main())
