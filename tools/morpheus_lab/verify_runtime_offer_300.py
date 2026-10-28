"""Pinned-runtime offline validation; no DB, network or operational activation.

The legacy ingest tests replace sys.modules['psycopg'] with a connection double.
The new runtime connects through google_service_scram_pg.connect_service instead.
Adapt only that test seam, rejecting the real driver, and exercise the SCRAM
contract separately without this adapter. No production file is modified.
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'nexus_integrado'),
                str(ROOT / 'nexus_integrado' / 'tests'), str(ROOT)]
MODULES = (
    'test_family_pilot_wsgi_ttl300',
    'test_family_pilot_offer_snapshot',
    'test_family_pilot_post_insert_deadline',
    'test_family_pilot_calendar_gate',
    'test_operator_whatsapp_split_mount',
)


def forbidden(*args, **kwargs):
    raise AssertionError('External I/O forbidden during offline validation')


def fixture_connection(dsn, **options):
    """Bridge old test fixtures only; never invoke real psycopg.connect."""
    driver = sys.modules.get('psycopg')
    if type(driver) is not SimpleNamespace or set(vars(driver)) != {'connect'}:
        raise AssertionError('Explicit legacy connection fixture required')
    if not callable(driver.connect):
        raise AssertionError('Invalid legacy connection fixture')
    return driver.connect(dsn, **options)


def run_modules(names, stream):
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    return dict(tests=result.testsRun, failures=len(result.failures),
                errors=len(result.errors), skips=len(result.skipped),
                passed=result.wasSuccessful())


def main():
    manifest_path = ROOT / 'tools/morpheus_lab/evidence/runtime-offer-20261028/source_manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for source in manifest['sources']:
        data = (ROOT / source['path']).read_bytes()
        actual = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if actual != source['git_blob_sha']:
            raise RuntimeError('Pinned runtime source changed: ' + source['path'])
    log = io.StringIO()
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        stack.enter_context(patch('socket.socket', side_effect=forbidden))
        stack.enter_context(patch('socket.create_connection', side_effect=forbidden))
        import psycopg
        from nexus_adaptacao import google_service_scram_pg as scram
        # A missing old-style fixture must not silently use the real driver.
        try:
            fixture_connection('postgresql://fixture@invalid.example/fixture')
        except AssertionError:
            pass
        else:
            raise AssertionError('Fixture adapter accepted the real driver')
        stack.enter_context(patch.object(psycopg, 'connect', side_effect=forbidden))
        stack.enter_context(patch.object(psycopg.Connection, 'connect', side_effect=forbidden))
        with patch.object(scram, 'connect_service', side_effect=fixture_connection):
            adapted = run_modules(MODULES, log)
        boundary = run_modules(('test_runtime_offer_300',), log)
        # Restore real factory: these tests mock only the driver connection.
        auth = run_modules(('test_google_service_scram_pg',), log)
    report = dict(scope='offline-only', runtime_base='496dfc8a0e61f6513ed1a3bae83b95c232aec41a',
                  verified_source_blobs=len(manifest['sources']),
                  fixture_adapted_contracts=adapted, scram_driver_contracts=auth,
                  exact_300_second_boundaries=boundary,
                  external_calls=0, real_postgresql=False, real_meta=False,
                  real_calendar=False, deployed=False,
                  passed=adapted['passed'] and auth['passed'] and boundary['passed'])
    sys.stderr.write(log.getvalue())
    print(json.dumps(report, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
