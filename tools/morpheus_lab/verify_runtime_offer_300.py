"""Pinned-runtime offline validation; no DB, network or operational activation.

Ingest tests mock the connection factory at their own dependency boundary.
No global compatibility adapter replaces that factory. The SCRAM contract is
exercised separately with its own driver doubles. No production file is modified.
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import sys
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
SENDER_MODULES = (
    'test_family_pilot_pg',
    'test_family_confirmation_provenance',
    'test_family_pilot_no_runtime_ddl',
    'test_family_pilot_interactive_bound',
    'test_family_pilot_receipts',
    'test_runtime_chain',
    'test_family_host',
)


def forbidden(*args, **kwargs):
    raise AssertionError('External I/O forbidden during offline validation')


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
        stack.enter_context(patch.object(psycopg, 'connect', side_effect=forbidden))
        stack.enter_context(patch.object(psycopg.Connection, 'connect', side_effect=forbidden))
        contracts = run_modules(MODULES, log)
        outbound = run_modules(SENDER_MODULES, log)
        boundary = run_modules(('test_runtime_offer_300',), log)
        # These tests mock only the driver connection, not the factory.
        auth = run_modules(('test_google_service_scram_pg',), log)
    report = dict(scope='offline-only', runtime_base='496dfc8a0e61f6513ed1a3bae83b95c232aec41a',
                  verified_source_blobs=len(manifest['sources']),
                  native_fixture_contracts=contracts, scram_driver_contracts=auth,
                  sender_receipt_host_contracts=outbound,
                  exact_300_second_boundaries=boundary,
                  external_calls=0, real_postgresql=False, real_meta=False,
                  real_calendar=False, deployed=False,
                  passed=all(group['passed'] for group in (contracts, outbound, auth, boundary)))
    sys.stderr.write(log.getvalue())
    print(json.dumps(report, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
