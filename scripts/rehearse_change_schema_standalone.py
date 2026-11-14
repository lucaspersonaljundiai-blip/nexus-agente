"""Structural rehearsal in a NEW private temporary PostgreSQL cluster only.

No DSN, existing data directory, socket, runtime START, provider or grant input.
Single-user backend is unsuitable for concurrency or runtime ACL acceptance.
Review ROLLBACK is changed only in in-memory disposable fixture copies.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from change_schema_catalog import CATALOG_SQL
from build_change_schema_delta import build as build_delta

SQL_NAMES = [
    'sql/trinity_test_booking_claim.sql',
] + ['nexus_integrado/sql/' + name + '.sql' for name in (
    'trinity_test_booking_claim_confirmed_v2', 'trinity_test_booking_claim_origin_release_v1',
    'pilot_shared_create_occupancy_v3', 'morpheus_changes_base_extracted',
    'morpheus_changes_occupancy_v2', 'family_confirmation_provenance_v1',
    'family_calendar_write_v1', 'family_calendar_availability_v1',
    'family_calendar_audit_outcomes_v1', 'family_pilot_window_twohour_REVIEW_ONLY',
    'pilot_refresh_fence_REVIEW_ONLY', 'family_cancel_integration_v3',
    'family_reschedule_integration_v3',
)]
BASE_WINDOW = "CREATE TABLE nexus_family_pilot_window(clinic_id TEXT PRIMARY KEY,opens_at timestamptz NOT NULL,closes_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),CONSTRAINT five_minutes_only CHECK(closes_at=opens_at+interval '5 minutes'));"


def literal(root, filename, name):
    tree = ast.parse((root/'nexus_integrado/nexus_adaptacao'/filename).read_text())
    node = next(node for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in node.targets))
    return ast.literal_eval(node.value)


def assert_sql(expression):
    return "DO $$ BEGIN IF NOT (" + expression + ") THEN RAISE EXCEPTION 'Rehearsal assertion failed'; END IF; END $$;"


def rehearse(root, bindir, manifest):
    # Refuse changed source before creating any database.
    for entry in manifest['files']:
        data = (root/entry['path']).read_bytes()
        actual = hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
        if actual != entry['git_blob']:
            raise ValueError('Source blob mismatch: '+entry['path'])
    if len(manifest['files']) != 19:
        raise ValueError('Expected exact 19-source dependency inventory')
    version = subprocess.check_output([str(bindir/'postgres'), '--version'], text=True).strip()
    if not version.startswith('postgres (PostgreSQL) 16.'):
        raise ValueError('This structural rehearsal requires PostgreSQL major 16')
    log = []; checks = []; snapshots = {}
    with tempfile.TemporaryDirectory(prefix='nexus-change-schema-') as temporary:
        data = Path(temporary)/'data'  # NEVER accepts an existing data directory.
        init = subprocess.run([str(bindir/'initdb'), '-D', str(data), '--no-locale',
            '--encoding=UTF8', '--auth=reject', '--username=agent'],
            text=True, capture_output=True, timeout=30)
        log.append(init.stdout+init.stderr)
        if init.returncode:
            raise RuntimeError('Disposable initdb failed')

        def run(sql, label, *, expected_error=None):
            # Preserve statements and comments; remove only blank lines so -j
            # cannot split a PL/pgSQL function at semicolon+two-newlines.
            sql = re.sub(r'(?m)^[ \t]*\n', '', sql)
            proc = subprocess.run([str(bindir/'postgres'), '--single', '-j',
                '-D', str(data), '-c', 'statement_timeout=5000', 'postgres'],
                input=sql.rstrip()+'\n\n', text=True, capture_output=True, timeout=20)
            output = proc.stdout+proc.stderr
            logged = re.sub(r'catalog_hex = "[0-9a-f]+"',
                'catalog_hex = "[snapshot retained separately]"', output)
            log.append('\nCASE '+label+'\n'+logged)
            errors = re.findall(r'(?:ERROR|FATAL|PANIC):[^\n]*', output)
            if expected_error is not None:
                if proc.returncode or len(errors) != 1 or expected_error not in errors[0]:
                    raise RuntimeError(label+': expected error not observed: '+str(errors))
            elif proc.returncode or errors:
                raise RuntimeError(label+': '+str(errors))
            return output

        def snapshot(label, *, retain=True):
            query = "SELECT encode(convert_to(catalog::text,'UTF8'),'hex') AS catalog_hex FROM ("+CATALOG_SQL+") q(catalog);"
            output = run('SET search_path=pg_catalog;'+query, 'catalog-'+label)
            match = re.search(r'catalog_hex = "([0-9a-f]+)"', output)
            if match is None: raise RuntimeError('Missing exact catalog response')
            value=json.loads(bytes.fromhex(match.group(1)))
            if retain:snapshots[label]=value
            return value

        definitions = [literal(root,'family_contacts_pg.py','_SCHEMA')]
        definitions += [literal(root,'family_pilot_pg.py',name) for name in
            ('_SESSION_SQL','_BOOKING_SQL','_EVENTS_SQL','_META_STATUS_SQL')]
        definitions += [BASE_WINDOW,literal(root,'family_pilot_window.py','_AUDIT_DDL')]
        definitions += list(literal(root,'family_pilot_receipts.py','_SCHEMA'))
        definitions += [literal(root,'google_write_policy_pg.py','SCHEMA_SQL')]
        for i, sql in enumerate(definitions): run(sql+';', 'definition-'+str(i))
        for name in SQL_NAMES:
            sql = (root/name).read_text()
            if name.endswith('family_cancel_integration_v3.sql'):
                snapshot('before_changes')
                run(sql, 'cancel-review-wrapper')
                run(assert_sql("to_regclass('public.nexus_family_cancel_confirmations') IS NULL AND NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='nexus_google_write_policy_v1' AND table_name='policies' AND column_name='cancel_authorized')"), 'cancel-review-rolled-back')
                checks.append('cancel_review_rolls_back_table_and_policy_column')
            if name.endswith('family_reschedule_integration_v3.sql'):
                run(sql, 'reschedule-review-wrapper')
                run(assert_sql("NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='nexus_google_write_policy_v1' AND table_name='policies' AND column_name='reschedule_authorized')"), 'reschedule-review-rolled-back')
                checks.append('reschedule_review_rolls_back_policy_column')
            # Transform only the terminal review transaction in a local copy.
            fixture, count = re.subn(r'ROLLBACK;\s*$', 'COMMIT;', sql)
            if 'REVIEW DEFAULT' in sql and count != 1:
                raise ValueError('Expected terminal review transaction')
            run(fixture, 'fixture-migration-'+name)
            if name.endswith('family_cancel_integration_v3.sql'): snapshot('after_cancel')
            if name.endswith('family_reschedule_integration_v3.sql'): snapshot('after_reschedule')
        checks.append('complete_ordered_dependency_chain_applies_in_disposable_cluster')
        run(assert_sql("(SELECT count(*)=2 AND bool_and(is_nullable='NO' AND column_default='false') FROM information_schema.columns WHERE table_schema='nexus_google_write_policy_v1' AND table_name='policies' AND column_name IN ('cancel_authorized','reschedule_authorized'))"), 'default-disabled-policy-columns')
        checks.append('cancel_and_reschedule_default_false_not_null')
        run(assert_sql("(SELECT count(*)=2 AND bool_and(condeferrable AND condeferred) FROM pg_constraint WHERE conrelid='public.nexus_family_cancel_confirmations'::regclass AND contype='f')"), 'deferred-source-foreign-keys')
        checks.append('two_sender_scoped_foreign_keys_are_initially_deferred')
        run(assert_sql("(SELECT count(*)=3 FROM pg_constraint WHERE conname IN ('bookings_occupancy_v2_shape','operations_occupancy_v2_shape','create_origin_release_v1_shape'))"), 'occupancy-constraints')
        checks.append('three_occupancy_constraints_preserved')
        pending = "INSERT INTO public.nexus_family_cancel_confirmations(clinic_id,contact_digest,challenge,snapshot_json,requested_event,expires_at) VALUES('fixture',repeat('a',64),repeat('b',32),'{}',repeat('c',64),clock_timestamp()+interval '5 minutes');"
        event = "INSERT INTO public.nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES('fixture',repeat('c',64),repeat('a',64),'','none');"
        run('BEGIN;'+pending+event+'COMMIT;', 'confirmation-before-source-same-transaction')
        checks.append('confirmation_can_precede_matching_sender_event_in_same_transaction')
        wrong = pending.replace("'fixture'", "'wrong-sender'")
        run('BEGIN;'+wrong+'COMMIT;', 'missing-source-rejected', expected_error='violates foreign key constraint')
        run(assert_sql("NOT EXISTS(SELECT FROM public.nexus_family_cancel_confirmations WHERE clinic_id='wrong-sender')"), 'failed-commit-retains-no-orphan')
        checks.append('missing_source_commit_fails_and_leaves_no_orphan')
        run("UPDATE public.nexus_family_cancel_confirmations SET confirmation_event=repeat('c',64),confirmation_digest=repeat('d',64),operation_id=repeat('e',64) WHERE clinic_id='fixture';", 'record-confirmation')
        run("UPDATE public.nexus_family_cancel_confirmations SET confirmation_digest=repeat('f',64) WHERE clinic_id='fixture';", 'confirmed-update-rejected', expected_error='Confirmed cancellation is immutable')
        run("DELETE FROM public.nexus_family_cancel_confirmations WHERE clinic_id='fixture';", 'confirmed-delete-rejected', expected_error='Confirmed cancellation is immutable')
        checks.append('confirmed_evidence_rejects_mutation_and_deletion')
        run("BEGIN; INSERT INTO public.nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text) VALUES('rollback',repeat('1',64),repeat('2',64),''); ROLLBACK;", 'explicit-data-rollback')
        run(assert_sql("NOT EXISTS(SELECT FROM public.nexus_family_pilot_events WHERE clinic_id='rollback')"), 'no-data-after-rollback')
        checks.append('explicit_transaction_rollback_removes_fixture_data')
        # Recreate the live-observed mixed schema in this OWN disposable cluster.
        # No arbitrary target, DSN or schema parameter is accepted.
        run('DROP SCHEMA public CASCADE; CREATE SCHEMA public; DROP SCHEMA morpheus_changes_v1 CASCADE; DROP SCHEMA nexus_google_write_policy_v1 CASCADE; DROP SCHEMA nexus_pilot_refresh_v1 CASCADE;', 'reset-owned-disposable-fixture')
        for i,sql in enumerate(definitions):run(sql+';','mixed-definition-'+str(i))
        for name in SQL_NAMES:
            if name.endswith('family_cancel_integration_v3.sql'):break
            run(re.sub(r'ROLLBACK;\s*$','COMMIT;',(root/name).read_text()),'mixed-base-'+name)
        cancel=(root/'nexus_integrado/sql/family_cancel_integration_v3.sql').read_text()
        updated=cancel.split('ALTER TABLE morpheus_changes_v1.bookings',1)[1]
        updated='ALTER TABLE morpheus_changes_v1.bookings'+updated.split('ALTER TABLE trinity_test_booking_claim',1)[0]
        run('BEGIN;'+updated+'COMMIT;','mixed-already-updated-two-constraints')
        mixed=snapshot('observed-mixed-state',retain=False)
        expected_mixed=dict(snapshots['before_changes'])
        for name in ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations'):
            expected_mixed[name]=snapshots['after_cancel'][name]
        if mixed!=expected_mixed:raise RuntimeError('Could not reproduce observed mixed structure')
        checks.append('observed_mixed_schema_reproduced_exactly')
        delta=build_delta(root)
        run(delta,'minimal-delta-review-rollback')
        if snapshot('delta-rollback-state',retain=False)!=mixed:
            raise RuntimeError('Minimal delta review did not fully roll back')
        checks.append('minimal_delta_review_preserves_entire_mixed_schema')
        run(re.sub(r'ROLLBACK;\s*$','COMMIT;',delta),'minimal-delta-owned-fixture-commit')
        if snapshot('minimal-delta-result',retain=False)!=snapshots['after_reschedule']:
            raise RuntimeError('Minimal delta result differs from full reviewed chain')
        checks.append('minimal_delta_matches_full_chain_without_replacing_two_existing_constraints')
    return dict(source_commit=manifest['source_commit'], postgres_version=version,
        source_blobs_verified=19, checks_passed=checks, checks_count=len(checks),
        mode='new disposable cluster; single-user backend; no listening sockets',
        temporary_cluster_removed=True, connected_database_modified=False,
        provider_called=False, fullflow_tests_executed=False,
        limitations=['No runtime ACL enforcement, concurrency, network/SCRAM or live integration proof',
                     'Not the historical PG16.15 fullflow suite; its identity/version guards were not changed',
                     'Connected schema columns/constraints and exact ACLs still require read-only comparison']), '\n'.join(log), snapshots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--postgres-bin-dir', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    report, log, snapshots = rehearse(args.source_root.resolve(), args.postgres_bin_dir.resolve(),
                           json.loads(args.manifest.read_text()))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir/'change-schema-rehearsal-20261114.json').write_text(json.dumps(report,indent=2)+'\n')
    (args.output_dir/'change-schema-rehearsal-20261114.log').write_text(log)
    (args.output_dir/'change-schema-expected-catalog-20261114.json').write_text(json.dumps(
        dict(source_commit=report['source_commit'], postgres_version=report['postgres_version'],
             snapshots=snapshots),indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__': main()
