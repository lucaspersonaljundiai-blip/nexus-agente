"""Bounded local CLI: durable enqueue, explicit consume, submit and readback."""
import argparse
from dataclasses import asdict
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import sqlite3
import sys
import time

from analyst.command_contract import AnalystCommand
from analyst.task_interface import AnalystTask
from analyst.operational.storage import Store, initialize
from link.worker_contract import ContractError, WorkerEvent, apply_event
from link.terminal_result import LocalResult, apply_terminal, read_terminal_receipt
from skynet.operational_worker import ANALYST, WORKER, FIXTURE, policy_task, validate, run as worker

LIMIT = 8192


class ReconciliationRequired(ContractError):
    """Admission may have committed; rejection must not imply no effect."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def parse(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ContractError('duplicate_json_field')
            result[key] = value
        return result
    if len(raw) > LIMIT:
        raise ContractError('command_too_large')
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError, RecursionError):
        raise ContractError('invalid_command_json') from None


def decode(body):
    try:
        if type(body) is not dict or type(body.get('task')) is not dict:
            raise ContractError('invalid_command_body')
        return AnalystCommand(**(body | {'task': AnalystTask(**body['task'])}))
    except TypeError:
        raise ContractError('invalid_command_fields') from None


def send(channel, value):
    channel.send_bytes(canonical(value).encode())


def receive(channel):
    if not channel.poll(10):
        raise ContractError('local_process_timeout')
    return parse(channel.recv_bytes(LIMIT))


def analyst(channel):
    body = receive(channel)
    send(channel, body)  # host knows this channel's role, not body['sender_id']
    try:
        delivery = receive(channel)
    except (EOFError, OSError, ContractError):
        channel.close()  # host rejected or withheld this dispatch
        return
    send(channel, dict(message_id=delivery['message_id'],
                       result_digest=digest(canonical(delivery)), analyst_pid=os.getpid()))
    channel.close()


class Child:
    def __init__(self, target):
        context = mp.get_context('spawn')
        self.channel, remote = context.Pipe()
        self.process = context.Process(target=target, args=(remote,))
        self.process.start()
        remote.close()

    def close(self):
        self.channel.close()
        self.process.join(1)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(3)


def event_id(message_id, suffix):
    return digest(message_id) + ':' + suffix


def status(store, message_id):
    # Local CLI invocation is authorized by the host OS account, not JSON identity.
    with store.connection(readonly=True) as db:
        row = db.execute('''SELECT b.raw,b.result,b.analyst_ack,b.task_id,t.state
          FROM command_binding b LEFT JOIN link_tasks t ON t.task_id=b.task_id
          WHERE b.message_id=?''',
                         (message_id,)).fetchone()
    if row is None:
        return {'status': 'not_found', 'message_id': message_id}
    command = decode(parse(row[0]))
    if (row[3] != command.task.task_id
            or command.message_id != message_id or command.task != policy_task(message_id)
            or command.sender_id != ANALYST or command.recipient_id != WORKER):
        raise ContractError('local_command_binding_mismatch')
    if row[1] is None:
        state = 'reconciliation_required'
        if row[4] == 'pending':
            state = 'pending' if int(time.time()) < command.valid_until else 'pending_expired'
        return {'status': state, 'message_id': message_id}
    receipt = read_terminal_receipt(store, event_id=event_id(message_id, 'done'),
        task_id=command.task.task_id, attempt=1, verified_agent_id=WORKER,
        authorized_task_ids=frozenset([command.task.task_id]), enabled=True)
    if receipt is None:
        raise ContractError('local_result_unavailable')
    result = parse(row[1])
    if type(result) is not dict:
        raise ContractError('local_result_mismatch')
    if (result.get('code') != receipt.result.code
            or result.get('executor_id') != receipt.agent_id
            or result.get('message_id') != message_id
            or result.get('correlation_id') != command.correlation_id
            or result.get('fixture_digest') != hashlib.sha256(FIXTURE).hexdigest()
            or result.get('reviewed') is not True):
        raise ContractError('local_result_mismatch')
    if row[2] is not None:
        ack = parse(row[2])
        if type(ack) is not dict:
            raise ContractError('local_ack_mismatch')
        if ack.get('message_id') != message_id or ack.get('result_digest') != digest(row[1]):
            raise ContractError('local_ack_mismatch')
    return dict(status='completed', result=result, result_digest=digest(row[1]),
                analyst_ack=row[2] is not None, self_ack=False)


def read_return(store, message_id, *, verified_recipient_id):
    """Historical return authorized by the host, not SELF-ACK or remote login.

    Local OS callers may read synthetic results as ANALYST. Never copy the
    principal from JSON; a remote caller requires a new authenticated boundary.
    """
    if type(verified_recipient_id) is not str or verified_recipient_id != ANALYST:
        raise ContractError('return_recipient_denied')
    return status(store, message_id)


def enqueue(store, body):
    """Persist the immutable command as pending; never start a worker."""
    return _submit(store, body, enqueue_only=True)


def consume(store, message_id, *, verified_executor_id):
    """Consume one pending command; never reset an admitted uncertain command.

    Host supplies the current executor independently of the stored envelope.
    Fixed local policy is checked under the claim lock and before execution.
    """
    if type(verified_executor_id) is not str or verified_executor_id != WORKER:
        raise ContractError('consumer_identity_denied')
    current = status(store, message_id)
    if current['status'] not in ('pending', 'completed'):
        return current
    with store.connection(readonly=True) as db:
        row = db.execute('SELECT raw FROM command_binding WHERE message_id=?',
                         (message_id,)).fetchone()
    if row is None:
        raise ContractError('unknown_command')
    return _submit(store, parse(row[0]), consume_pending=True)


def submit(store, body):
    """Compatible immediate path; existing pending commands require consume."""
    return _submit(store, body)


def _submit(store, body, *, enqueue_only=False, consume_pending=False):
    source = Child(analyst)
    destination = None
    admitted = False
    try:
        send(source.channel, body)
        command = decode(receive(source.channel))
        validate(command)
        raw = canonical(asdict(command))
        with store.transaction() as tx:
            existing = tx.db.execute('SELECT raw FROM command_binding WHERE message_id=?',
                                     (command.message_id,)).fetchone()
            if existing and existing[0] != raw:
                raise ContractError('command_id_conflict')
            if consume_pending and not existing:
                raise ContractError('unknown_command')
            admitted = True  # writes/commit or previous admission can be uncertain
            execute = not existing and not enqueue_only
            if not existing:
                tx.db.execute('INSERT INTO link_tasks VALUES(?,?,?,?,?,?)',
                    (command.task.task_id, WORKER, 1, command.valid_until,
                     'pending' if enqueue_only else 'claimed', 0))
                tx.db.execute('INSERT INTO command_binding VALUES(?,?,?,NULL,NULL)',
                    (command.message_id, raw, command.task.task_id))
            elif consume_pending:
                validate(command)  # current time after acquiring the admission lock
                state = tx.db.execute('SELECT state FROM link_tasks WHERE task_id=?',
                                      (command.task.task_id,)).fetchone()
                if state and state[0] == 'pending':
                    changed = tx.db.execute('''UPDATE link_tasks SET state='claimed'
                      WHERE task_id=? AND state='pending' AND agent_id=? AND attempt=1
                      AND lease_until=? AND last_timestamp=0
                      AND NOT EXISTS (SELECT 1 FROM link_event_receipts WHERE task_id=?)''',
                      (command.task.task_id, WORKER, command.valid_until, command.task.task_id))
                    if changed.rowcount != 1:
                        raise ContractError('pending_claim_conflict')
                    execute = True
        if enqueue_only:
            return read_return(store, command.message_id, verified_recipient_id=ANALYST)
        if execute:
            authority = dict(verified_agent_id=WORKER,
                authorized_task_ids=frozenset([command.task.task_id]), clock=lambda:int(time.time()))
            start = WorkerEvent(command.task.task_id, WORKER, event_id(command.message_id,'start'),
                                command.valid_until, 1, int(time.time()), 'running')
            if apply_event(store, start, **authority) != 'accepted':
                raise ContractError('reconciliation_required')
            validate(command)  # after durable admission, immediately before worker
            destination = Child(worker)
            send(destination.channel, asdict(command))
            result = receive(destination.channel)
            if (result.get('message_id') != command.message_id
                    or result.get('correlation_id') != command.correlation_id
                    or result.get('executor_id') != WORKER
                    or result.get('worker_pid') != destination.process.pid
                    or result.get('reviewed') is not True or result.get('code') != 'completed'
                    or result.get('fixture_digest') != hashlib.sha256(FIXTURE).hexdigest()):
                raise ContractError('invalid_worker_result')
            store.output = canonical(result)
            done = WorkerEvent(command.task.task_id, WORKER, event_id(command.message_id,'done'),
                               command.valid_until, 1, int(time.time()), 'succeeded')
            if apply_terminal(store, done, LocalResult('completed'), **authority) != 'accepted':
                raise ContractError('reconciliation_required')
        answer = status(store, command.message_id)
        if answer['status'] != 'completed':
            return answer  # no second worker on unfinished/uncertain command
        validate(command)
        send(source.channel, answer['result'])
        ack = receive(source.channel)
        if (ack.get('message_id') != command.message_id
                or ack.get('result_digest') != answer['result_digest']
                or ack.get('analyst_pid') != source.process.pid):
            raise ContractError('invalid_analyst_ack')
        with store.transaction() as tx:
            tx.db.execute('UPDATE command_binding SET analyst_ack=? WHERE message_id=?',
                          (canonical(ack), command.message_id))
        answer = status(store, command.message_id)
        answer.update(analyst_pid=source.process.pid, host_pid=os.getpid())
        return answer
    except ContractError:
        if admitted:
            raise ReconciliationRequired('dispatch_requires_reconciliation') from None
        raise
    finally:
        if destination:
            destination.close()
        source.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['init','enqueue','consume','submit','status'])
    parser.add_argument('--db', required=True)
    parser.add_argument('--command')
    parser.add_argument('--message-id')
    args = parser.parse_args()
    try:
        if args.action == 'init':
            initialize(args.db)
            answer = {'status': 'initialized', 'backend': 'local_sqlite'}
        elif args.action in ('status', 'consume'):
            if not args.message_id:
                raise ContractError('message_id_required')
            store = Store(args.db)
            answer = (read_return(store, args.message_id, verified_recipient_id=ANALYST)
                      if args.action == 'status' else
                      consume(store, args.message_id, verified_executor_id=WORKER))
        else:
            if not args.command:
                raise ContractError('command_file_required')
            with open(args.command, 'rb') as stream:
                body = parse(stream.read(LIMIT + 1))
            answer = (enqueue if args.action == 'enqueue' else submit)(Store(args.db), body)
        print(canonical(answer))
        return 0
    except ReconciliationRequired:
        print(canonical({'status':'reconciliation_required','next_step':'status_no_reinvoke'}))
        return 3
    except ContractError as error:
        print(canonical({'status':'rejected','reason':str(error)}))
        return 2
    except (OSError, sqlite3.Error, EOFError, ValueError, KeyError):
        # A failure after admission may have persisted effects: consult status.
        print(canonical({'status':'unavailable','reason':'local_operation_failed',
                         'next_step':'status_then_reconcile_no_blind_retry'}))
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
