"""Explicit, isolated PostgreSQL composition probe. Never a deployed agent."""
import argparse
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import unittest
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def check_sources():
    manifest = json.loads((HERE / 'sources.json').read_text())
    for item in manifest['files']:
        data = (ROOT / item['path']).read_bytes()
        digest = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if digest != item['blob_sha']:
            raise ValueError('source_mismatch: ' + item['path'])
    return len(manifest['files'])


def validate_target(socket_dir, database):
    path = Path(socket_dir)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('absolute_local_socket_directory_required')
    if not re.fullmatch(r'nexus_link_lab_[0-9a-f]{16}', database):
        raise ValueError('isolated_database_name_required')
    endpoint = path / '.s.PGSQL.5432'
    if not endpoint.exists() or not stat.S_ISSOCK(endpoint.stat().st_mode):
        raise ValueError('local_postgresql_socket_required')


class FaultConnection:
    """Inject failure around real PG transactions; SQL is never translated."""
    def __init__(self, conn, mode):
        self.conn, self.mode, self.terminal = conn, mode, False
    def __enter__(self):
        self.conn.__enter__()
        return self
    def __exit__(self, *args):
        return self.conn.__exit__(*args)
    @contextmanager
    def transaction(self):
        with self.conn.transaction():
            yield
        if self.terminal and self.mode == 'unknown_commit':
            raise RuntimeError('synthetic_lost_commit_ack')
    def execute(self, query, params):
        cursor = self.conn.execute(query, params)
        if 'INSERT INTO link_event_receipts' in query and 'terminal_result' in query:
            self.terminal = True
            if self.mode == 'rollback':
                raise RuntimeError('synthetic_after_terminal_insert')
        return cursor


class PostgreSQLComposition(unittest.TestCase):
    connect_raw = None

    def connect(self, *, autocommit=False):
        return self.connect_raw(autocommit=autocommit,
            options='-c search_path=' + self.schema + ',pg_catalog -c statement_timeout=5000 -c lock_timeout=2000')

    def setUp(self):
        self.schema = 'link_probe_' + uuid.uuid4().hex
        with self.connect_raw(autocommit=True) as conn:
            conn.execute('CREATE SCHEMA ' + self.schema)
        self.addCleanup(self.drop_schema)
        with self.connect(autocommit=True) as conn:
            conn.execute((HERE / 'schema_v2.sql').read_text())
            conn.execute((ROOT / 'link/terminal_result_v2.sql').read_text())
            conn.execute((ROOT / 'link/terminal_consumption_ack_v1.sql').read_text())
        self.profile = load_profile()
        self.task = AnalystTask('github:fixture/repo:113', 'diagnose_offline', '1.0.0')
        self.scope = frozenset([self.task.task_id])
        self.calls = 0
        with self.connect() as conn:
            conn.execute('INSERT INTO link_tasks(task_id,priority,state,required_capability) VALUES(%s,0,%s,%s)',
                         (self.task.task_id, 'ready', 'diagnose_offline'))
        self.ledger = PgLedger(self.connect)

    def drop_schema(self):
        with self.connect_raw(autocommit=True) as conn:
            conn.execute('DROP SCHEMA ' + self.schema + ' CASCADE')

    def claim_params(self, agent=None):
        return dict(task_id=self.task.task_id, capabilities=['diagnose_offline'],
                    agent_id=agent or self.profile.agent_id, lease_seconds=90)

    def claim(self):
        with self.connect() as conn:
            row = conn.execute(CLAIM_SQL, self.claim_params()).fetchone()
        self.assertIsNotNone(row)
        self.lease = Lease(row[0], row[1], row[2], int(row[3].timestamp()))
        return self.lease

    def handler(self, task):
        self.calls += 1
        return LocalResult('completed')

    def execute_task(self, ledger=None):
        return execute_local(profile=self.profile, task=self.task, lease=self.lease,
            verified_agent_id=self.profile.agent_id, authorized_task_ids=self.scope,
            ledger=ledger or self.ledger, handler=self.handler, clock=lambda: int(time.time()),
            start_event_id='start', terminal_event_id='done', enabled=True, persist_result=True)

    def read(self):
        return read_terminal_receipt(self.ledger, event_id='done', task_id=self.task.task_id,
            attempt=self.lease.attempt, verified_agent_id=self.profile.agent_id,
            authorized_task_ids=self.scope, enabled=True)

    def ack(self, receipt, **overrides):
        options = dict(receipt=receipt, verified_agent_id=self.profile.agent_id,
                       authorized_task_ids=self.scope, enabled=True)
        options.update(overrides)
        return acknowledge_terminal(self.ledger, **options)

    def test_result_read_self_ack_and_idempotent_replay(self):
        self.claim()
        outcome = self.execute_task()
        self.assertTrue(outcome.terminal_recorded)
        self.assertEqual(outcome.result, LocalResult('completed'))
        receipt = self.read()
        with self.connect() as conn:
            self.assertIsNone(conn.execute("SELECT consumed_by FROM link_event_receipts WHERE event_id='done'").fetchone()[0])
        self.assertEqual(self.ack(receipt).status, 'acknowledged')
        self.assertEqual(self.ack(receipt).status, 'duplicate')
        self.assertTrue(self.execute_task().reconciliation_required)
        self.assertEqual(self.calls, 1)

    def test_two_connections_cannot_claim_same_locked_task(self):
        # Overlapping real transactions; not a simulated three-worker runtime.
        with self.connect() as first, self.connect() as second:
            winner = first.execute(CLAIM_SQL, self.claim_params()).fetchone()
            loser = second.execute(CLAIM_SQL, self.claim_params('worker-two')).fetchone()
            self.assertIsNotNone(winner)
            self.assertIsNone(loser)
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT attempt FROM link_tasks').fetchone()[0], 1)

    def test_terminal_writes_rollback_together(self):
        self.claim()
        ledger = PgLedger(lambda: FaultConnection(self.connect(), 'rollback'))
        outcome = self.execute_task(ledger)
        self.assertTrue(outcome.reconciliation_required)
        self.assertIsNone(self.read())
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT state FROM link_tasks').fetchone()[0], 'running')
            self.assertEqual(conn.execute('SELECT event_id FROM link_event_receipts').fetchall(), [('start',)])
        self.assertEqual(self.calls, 1)

    def test_unknown_commit_reconciles_by_read_without_handler_retry(self):
        self.claim()
        ledger = PgLedger(lambda: FaultConnection(self.connect(), 'unknown_commit'))
        outcome = self.execute_task(ledger)
        self.assertTrue(outcome.reconciliation_required)
        self.assertFalse(outcome.terminal_recorded)
        self.assertEqual(self.read().result, LocalResult('completed'))
        self.assertTrue(self.execute_task().reconciliation_required)
        self.assertEqual(self.calls, 1)

    def test_wrong_digest_identity_scope_do_not_ack(self):
        self.claim()
        self.assertTrue(self.execute_task().terminal_recorded)
        receipt = self.read()
        for altered, overrides in [(replace(receipt, digest='0'*64), {}),
                (receipt, {'verified_agent_id': 'other'}),
                (receipt, {'authorized_task_ids': frozenset()})]:
            self.assertTrue(self.ack(altered, **overrides).reconciliation_required)
        with self.connect() as conn:
            self.assertIsNone(conn.execute("SELECT consumed_by FROM link_event_receipts WHERE event_id='done'").fetchone()[0])

    def test_recovery_fences_old_generation(self):
        old = self.claim()
        with self.connect() as conn:
            conn.execute("UPDATE link_tasks SET lease_until=clock_timestamp()-interval '1 second'")
            self.assertEqual(len(conn.execute(RECOVER_SQL, {'batch_size': 1}).fetchall()), 1)
        self.claim()
        self.assertEqual(self.lease.attempt, old.attempt+1)
        stale = WorkerEvent(self.task.task_id, old.agent_id, 'stale', old.lease_until,
                            old.attempt, int(time.time()), 'running')
        with self.assertRaisesRegex(ContractError, 'stale_owner'):
            apply_event(self.ledger, stale, verified_agent_id=old.agent_id,
                        authorized_task_ids=self.scope, clock=lambda: int(time.time()))
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0], 0)

    def test_missing_result_column_stops_before_handler(self):
        self.claim()
        with self.connect() as conn:
            conn.execute('ALTER TABLE link_event_receipts DROP COLUMN terminal_result CASCADE')
        self.assertTrue(self.execute_task().reconciliation_required)
        self.assertEqual(self.calls, 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated', action='store_true')
    parser.add_argument('--socket')
    parser.add_argument('--database')
    args = parser.parse_args(argv)
    try:
        print('Verified original source blobs:', check_sources())
        if not args.run_isolated:
            print('PREPARED ONLY: no database contacted; 0 PostgreSQL tests executed.')
            return 0
        if not args.socket or not args.database:
            raise ValueError('explicit_socket_and_database_required')
        validate_target(args.socket, args.database)
        # Do not inherit PGHOSTADDR, PGSERVICE, PGPASSFILE or other connection settings.
        for name in list(os.environ):
            if name.startswith('PG'):
                del os.environ[name]
        import psycopg
        def connect_raw(**kwargs):
            return psycopg.connect(host=args.socket, port=5432, dbname=args.database,
                user='postgres', password='', passfile='/dev/null', connect_timeout=5, **kwargs)
        with connect_raw() as conn:
            db, address, version = conn.execute("SELECT current_database(),inet_server_addr(),current_setting('server_version_num')").fetchone()
            if db != args.database or address is not None or int(version)//10000 != 16:
                raise ValueError('isolated_postgresql16_required')
            print('PostgreSQL:', version, 'driver:', psycopg.__version__, 'transport: Unix socket')
        sys.path.insert(0, str(ROOT))
        global load_profile, AnalystTask, PgLedger, Lease, LocalResult, execute_local
        global read_terminal_receipt, acknowledge_terminal, WorkerEvent, ContractError, apply_event
        global CLAIM_SQL, RECOVER_SQL
        from analyst.task_interface import load_profile, AnalystTask
        from analyst.executor import execute_local
        from link.ledger_pg import PgLedger
        from link.terminal_result import LocalResult, read_terminal_receipt, acknowledge_terminal
        from link.worker_contract import Lease, WorkerEvent, ContractError, apply_event
        spec = importlib.util.spec_from_file_location('pinned_claim_fixture', HERE/'claim_sql.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        CLAIM_SQL, RECOVER_SQL = module.CLAIM_SQL, module.RECOVER_SQL
        PostgreSQLComposition.connect_raw = staticmethod(connect_raw)
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PostgreSQLComposition))
        return 0 if result.wasSuccessful() else 1
    except (ValueError, OSError, ImportError) as error:
        print('BLOCKED:', type(error).__name__, str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
