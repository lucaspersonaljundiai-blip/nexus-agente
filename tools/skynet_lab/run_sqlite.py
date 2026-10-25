"""Bounded two-process SQLite transport rehearsal; never a production worker."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import sqlite3
import tempfile
import time
from types import SimpleNamespace

from analyst.command_contract import AnalystCommand, validate_command
from analyst.task_interface import AnalystTask, load_profile
from analyst.test_terminal_result import Bridge
from link.ledger_pg import PgLedger
from link.terminal_result import LocalResult, apply_terminal, read_terminal_receipt
from link.worker_contract import ContractError, WorkerEvent, apply_event

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ANALYST = 'analyst-operational'
WORKER = 'skynet-test-worker'
TASK = AnalystTask('github:synthetic/lab:128', 'review_evidence', '1.0.0')
FIXTURE = b'{"synthetic":true,"evidence_count":3,"expected_count":3}'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def send(channel, value):
    channel.send_bytes(canonical(value).encode())


def receive(channel):
    if not channel.poll(10):
        raise RuntimeError('lab_channel_timeout')
    return json.loads(channel.recv_bytes(8192))


def child(channel, role):
    # Role is assigned by spawn arguments, never selected by incoming JSON.
    send(channel, {'pid': os.getpid()})
    invocations = 0
    for _ in range(64):
        request = receive(channel)
        if request['op'] == 'stop':
            return
        if role == ANALYST and request['op'] == 'submit':
            send(channel, request['command'])
        elif role == ANALYST and request['op'] == 'deliver':
            result = request['result']
            if (result['executor_id'] != WORKER or result['code'] != 'completed'
                    or result['fixture_digest'] != hashlib.sha256(FIXTURE).hexdigest()):
                raise RuntimeError('unexpected_synthetic_result')
            send(channel, {'message_id': result['message_id'],
                           'result_digest': digest(canonical(result))})
        elif role == WORKER and request['op'] == 'review':
            # Check command expiry again in the receiving process before effect.
            body = request['command']
            command = AnalystCommand(**(body | {'task': AnalystTask(**body['task'])}))
            validate_command(command, profile=load_profile(),
                verified_sender_id=ANALYST, authorized_recipient_id=WORKER,
                authorized_task=TASK, authorization_valid_from=1,
                authorization_valid_until=2**63-1, now=int(time.time()))
            # This is the only synthetic handler. No provider/model is called.
            evidence = json.loads(FIXTURE)
            invocations += 1
            send(channel, {'reviewed': evidence['evidence_count'] == evidence['expected_count'],
                           'fixture_digest': hashlib.sha256(FIXTURE).hexdigest(),
                           'pid': os.getpid(), 'invocation_index': invocations,
                           'message_id': request['command']['message_id'],
                           'correlation_id': request['command']['correlation_id']})
        else:
            raise RuntimeError('role_operation_denied')
    raise RuntimeError('lab_message_budget_exhausted')


class ResultBridge(Bridge):
    """Extend the existing TEST-ONLY SQL translator with atomic lab result data."""
    def execute(self, sql, params):
        row = super().execute(sql, params)
        if 'INSERT INTO link_event_receipts' in sql and 'terminal_result' in sql:
            changed = self.db.execute(
                'UPDATE lab_binding SET result=? WHERE message_id=? AND result IS NULL',
                (self.owner.result, self.owner.message_id))
            if changed.rowcount != 1:
                raise RuntimeError('lab_result_conflict')
        return row


class Lab:
    def __init__(self, path):
        self.path = str(path)
        self.owner = SimpleNamespace(path=self.path, fail=None, unknown=False,
                                     result=None, message_id=None)
        self.ledger = PgLedger(lambda: ResultBridge(self.owner))
        self.allowed = True
        self.calls = 0
        with sqlite3.connect(self.path) as db:
            # SQLite adaptation of corrected PR117 columns/state preservation,
            # plus PR119 result/consumption columns. NOT PostgreSQL DDL execution.
            db.executescript('''
              CREATE TABLE link_tasks(task_id TEXT PRIMARY KEY, agent_id TEXT,
                attempt INTEGER, lease_until INTEGER, state TEXT,
                last_timestamp INTEGER, updated_at INTEGER);
              CREATE TABLE link_event_receipts(event_id TEXT PRIMARY KEY,
                digest TEXT, task_id TEXT, terminal_result TEXT, consumed_by TEXT);
              CREATE TABLE lab_binding(message_id TEXT PRIMARY KEY, raw TEXT NOT NULL,
                task_id TEXT UNIQUE NOT NULL, result TEXT, analyst_ack TEXT);
            ''')
        self.children = []
        self.channels = {}
        self.pids = {}
        context = mp.get_context('spawn')
        for role in (ANALYST, WORKER):
            host_end, child_end = context.Pipe()
            process = context.Process(target=child, args=(child_end, role))
            process.start()
            child_end.close()
            self.children.append(process)
            self.channels[role] = host_end
            self.pids[role] = receive(host_end)['pid']
        if len({os.getpid(), *self.pids.values()}) != 3:
            raise RuntimeError('distinct_processes_required')

    def close(self):
        for channel in self.channels.values():
            try:
                send(channel, {'op': 'stop'})
            except (BrokenPipeError, EOFError, OSError):
                pass
            channel.close()
        for process in self.children:
            process.join(3)
            if process.is_alive():
                process.terminate()
                process.join(3)
            if process.exitcode != 0:
                raise RuntimeError('lab_child_failed')

    @contextmanager
    def transaction(self):
        with sqlite3.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def validate(self, command, principal):
        validate_command(command, profile=load_profile(), verified_sender_id=principal,
            authorized_recipient_id=WORKER, authorized_task=TASK if self.allowed else None,
            authorization_valid_from=1, authorization_valid_until=2**63-1,
            now=int(time.time()))

    def submit(self, wire, *, lost_ack=False, effect_gap=False):
        send(self.channels[ANALYST], {'op': 'submit', 'command': wire})
        body = receive(self.channels[ANALYST])
        # This channel's principal is host-owned, not body['sender_id'].
        command = AnalystCommand(**(body | {'task': AnalystTask(**body['task'])}))
        self.validate(command, ANALYST)
        raw = canonical(asdict(command))
        with self.transaction() as db:
            existing = db.execute('SELECT raw FROM lab_binding WHERE message_id=?',
                                  (command.message_id,)).fetchone()
            if existing and existing[0] != raw:
                raise ContractError('command_id_conflict')
            if not existing:
                # Binding and sole initial claim commit together in disposable DB.
                # UNIQUE task_id forbids bypass with a fresh message ID.
                db.execute('INSERT INTO lab_binding VALUES(?,?,?,NULL,NULL)',
                           (command.message_id, raw, TASK.task_id))
                db.execute('INSERT INTO link_tasks VALUES(?,?,?,?,?,?,?)',
                           (TASK.task_id, WORKER, 1, command.valid_until, 'claimed', 0,
                            int(time.time())))
        if existing:
            return self.deliver(command, lost_ack=lost_ack)
        self.validate(command, ANALYST)
        event = WorkerEvent(TASK.task_id, WORKER, 'lab-start', command.valid_until,
                            1, int(time.time()), 'running')
        authority = dict(verified_agent_id=WORKER,
                         authorized_task_ids=frozenset([TASK.task_id]),
                         clock=lambda: int(time.time()))
        if apply_event(self.ledger, event, **authority) != 'accepted':
            raise RuntimeError('admission_uncertain')
        # Revalidate after durable start and immediately before sending work.
        self.validate(command, ANALYST)
        self.calls += 1
        send(self.channels[WORKER], {'op': 'review', 'command': asdict(command)})
        output = receive(self.channels[WORKER])
        if (output.get('pid') != self.pids[WORKER] or output.get('reviewed') is not True
                or output.get('invocation_index') != 1
                or output.get('message_id') != command.message_id
                or output.get('correlation_id') != command.correlation_id
                or output.get('fixture_digest') != hashlib.sha256(FIXTURE).hexdigest()):
            raise RuntimeError('invalid_worker_result')
        if effect_gap:
            # Simulates interruption after effect before terminal persistence.
            return {'status': 'reconciliation_required'}
        result = dict(executor_id=WORKER, code='completed', **output)
        self.owner.result = canonical(result)
        self.owner.message_id = command.message_id
        done = WorkerEvent(TASK.task_id, WORKER, 'lab-done', command.valid_until,
                           1, int(time.time()), 'succeeded')
        if apply_terminal(self.ledger, done, LocalResult('completed'), **authority) != 'accepted':
            raise RuntimeError('terminal_commit_uncertain')
        return self.deliver(command, lost_ack=lost_ack)

    def deliver(self, command, *, lost_ack=False):
        self.validate(command, ANALYST)
        # Host reads on behalf of its WORKER channel principal, then separately
        # authorizes delivery to its ANALYST channel. Analyst never impersonates it.
        receipt = read_terminal_receipt(self.ledger, event_id='lab-done',
            task_id=TASK.task_id, attempt=1, verified_agent_id=WORKER,
            authorized_task_ids=frozenset([TASK.task_id]), enabled=True)
        if receipt is None:
            return {'status': 'reconciliation_required'}
        with self.transaction() as db:
            row = db.execute('SELECT raw,result FROM lab_binding WHERE message_id=?',
                             (command.message_id,)).fetchone()
            if not row or row[0] != canonical(asdict(command)) or row[1] is None:
                raise RuntimeError('result_binding_unavailable')
            result = json.loads(row[1])
        if result['code'] != receipt.result.code or result['executor_id'] != receipt.agent_id:
            raise RuntimeError('result_binding_mismatch')
        self.validate(command, ANALYST)
        send(self.channels[ANALYST], {'op': 'deliver', 'result': result})
        ack = receive(self.channels[ANALYST])
        expected = {'message_id': command.message_id, 'result_digest': digest(row[1])}
        if ack != expected:
            raise RuntimeError('invalid_analyst_ack')
        if not lost_ack:
            with self.transaction() as db:
                db.execute('UPDATE lab_binding SET analyst_ack=? WHERE message_id=?',
                           (canonical(ack), command.message_id))
        # Separate transactions/readback; consumed_by remains NULL (no SELF-ACK).
        with self.transaction() as db:
            stored = db.execute('SELECT analyst_ack FROM lab_binding WHERE message_id=?',
                                (command.message_id,)).fetchone()[0]
            consumed = db.execute("SELECT consumed_by FROM link_event_receipts WHERE event_id='lab-done'").fetchone()[0]
        assert consumed is None
        return {'status': 'received' if stored else 'ack_missing', 'result': result,
                'result_digest': expected['result_digest'], 'analyst_ack': stored is not None,
                'terminal_digest': receipt.digest, 'self_ack': False}


def check_sources():
    manifest = json.loads((HERE / 'sources.json').read_text())
    for item in manifest['files']:
        data = (ROOT / item['path']).read_bytes()
        actual = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if actual != item['blob_sha']:
            raise RuntimeError('pinned_source_mismatch')
    return manifest


def main():
    if not __debug__:
        raise RuntimeError('assertions_required_for_lab_evidence')
    manifest = check_sources()
    now = int(time.time())
    command = AnalystCommand('lab-message-1', 'lab-correlation-1', ANALYST, WORKER,
                             TASK, now, now + 120)
    wire = asdict(command)
    evidence = {'kind': 'SQLite local transport rehearsal; not operational Skynet',
                'base_sha': manifest['base_commit'], 'host_pid': os.getpid(),
                'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
                'timestamp': now, 'cases': {}}
    with tempfile.TemporaryDirectory(prefix='nexus-skynet-lab-') as directory:
        lab = Lab(Path(directory) / 'roundtrip.sqlite')
        try:
            for label, altered in [('wrong_sender', wire | {'sender_id': WORKER}),
                                   ('wrong_recipient', wire | {'recipient_id': 'other'})]:
                try:
                    lab.submit(altered)
                    raise AssertionError('invalid_authority_accepted')
                except ContractError:
                    evidence['cases'][label] = 'PASS: no execution'
            lab.allowed = False
            try:
                lab.submit(wire)
                raise AssertionError('revocation_ignored')
            except ContractError:
                evidence['cases']['revoked'] = 'PASS: no execution'
            lab.allowed = True
            assert lab.calls == 0
            first = lab.submit(wire, lost_ack=True)
            assert first['status'] == 'ack_missing' and lab.calls == 1
            second = lab.submit(wire)
            third = lab.submit(wire)
            assert second == third and second['analyst_ack'] and lab.calls == 1
            assert first['result'] == second['result']
            evidence.update(pids=lab.pids, roundtrip=second, handler_calls=lab.calls)
            evidence['cases']['lost_ack_readback'] = 'PASS: persisted result, no reinvocation'
            evidence['cases']['exact_replay'] = 'PASS: one invocation'
            try:
                lab.submit(wire | {'correlation_id': 'changed'})
                raise AssertionError('conflicting_content_accepted')
            except ContractError as error:
                assert str(error) == 'command_id_conflict'
                evidence['cases']['conflicting_message'] = 'PASS: rejected'
            assert lab.calls == 1
        finally:
            lab.close()
        lab = Lab(Path(directory) / 'effect-gap.sqlite')
        try:
            assert lab.submit(wire, effect_gap=True)['status'] == 'reconciliation_required'
            assert lab.submit(wire)['status'] == 'reconciliation_required'
            assert lab.calls == 1
            evidence['cases']['effect_before_persist_failure'] = 'PASS: reconcile, no reinvocation'
        finally:
            lab.close()
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
