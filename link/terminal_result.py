"""Opt-in terminal/result atomicity on the EXISTING LINK ledger, not a queue.

Codes describe local execution only, never analytical correctness or delivery.
Host authentication/scope and durable ledger remain external prerequisites.
Reading a committed result is NOT a consumer acknowledgment. No retry/dispatch.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import re

if __package__:
    from .worker_contract import ContractError, WorkerEvent, apply_event, decode_worker_event
else:
    from worker_contract import ContractError, WorkerEvent, apply_event, decode_worker_event


@dataclass(frozen=True)
class LocalResult:
    code: str

    def __post_init__(self):
        if type(self.code) is not str or self.code not in (
                'completed', 'needs_review', 'handler_failed', 'invalid_result'):
            raise ContractError('invalid_result')

    @property
    def status(self):
        return 'failed' if self.code in ('handler_failed', 'invalid_result') else 'succeeded'


def encode_terminal(event, result):
    if (type(event) is not WorkerEvent or type(result) is not LocalResult
            or event.status != result.status):
        raise ContractError('invalid_terminal_result')
    LocalResult(result.code)  # revalidate even if a trusted host mutated a frozen DTO
    raw = json.dumps({'version': 2, 'event': asdict(event),
                      'result': {'code': result.code}}, sort_keys=True, separators=(',', ':'))
    if len(raw.encode('utf-8')) > 4096:
        raise ContractError('invalid_result_size')
    return raw


def terminal_digest(raw):
    return hashlib.sha256(b'link-terminal-result-v2\0' + raw.encode('utf-8')).hexdigest()


def decode_terminal(raw, digest):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError()
            obj[key] = value
        return obj
    try:
        if type(raw) is not str or len(raw.encode('utf-8')) > 4096:
            raise ValueError()
        data = json.loads(raw, object_pairs_hook=unique)
        if (type(data) is not dict or set(data) != {'version', 'event', 'result'}
                or type(data['version']) is not int or data['version'] != 2
                or type(data['result']) is not dict or set(data['result']) != {'code'}):
            raise ValueError()
        event = decode_worker_event(json.dumps(data['event']).encode('utf-8'))
        result = LocalResult(data['result']['code'])
        if raw != encode_terminal(event, result) or digest != terminal_digest(raw):
            raise ValueError()
        return event, result
    except Exception:
        raise ContractError('invalid_terminal_receipt') from None


def apply_terminal(ledger, event, result, **authority):
    """Reuse v1 authorization/fencing/time checks without a second transaction.

The adaptation translates only a MATCHING v2 receipt to the v1 digest expected
by apply_event. Changed result, v1 receipt, or any conflicting event fails closed.
record_terminal must update lease and insert the full receipt atomically.
"""
    raw = encode_terminal(event, result)
    digest = terminal_digest(raw)

    class BoundTransaction:
        def __init__(self, tx): self.tx = tx
        def receipt(self, event_id):
            stored = self.tx.receipt(event_id)
            if stored is None:
                return None
            if stored != digest:
                raise ContractError('event_id_conflict')
            row = self.tx.terminal_receipt(event_id)
            if row != (digest, raw):
                raise ContractError('invalid_terminal_receipt')
            return event.digest()
        def lease(self, task_id): return self.tx.lease(task_id)
        def record(self, next_event, lease):
            self.tx.record_terminal(next_event, lease, result)

    class BoundLedger:
        @contextmanager
        def transaction(self):
            with ledger.transaction() as tx:
                yield BoundTransaction(tx)

    return apply_event(BoundLedger(), event, **authority)


@dataclass(frozen=True)
class TerminalReceipt:
    event_id: str
    task_id: str
    attempt: int
    agent_id: str
    digest: str
    result: LocalResult

    def __post_init__(self):
        if (type(self.attempt) is not int or self.attempt < 1 or
                type(self.digest) is not str or not re.fullmatch('[0-9a-f]{64}', self.digest)
                or type(self.result) is not LocalResult or
                any(type(value) is not str or not re.fullmatch(
                    r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}', value)
                    for value in (self.event_id, self.task_id, self.agent_id))):
            raise ContractError('invalid_terminal_reference')


@dataclass(frozen=True)
class ConsumptionAck:
    status: str
    acknowledged: bool = False
    reconciliation_required: bool = False
    retry_allowed: bool = False


def read_terminal_receipt(ledger, *, event_id, task_id, attempt, verified_agent_id,
                  authorized_task_ids, enabled=False):
    """Return typed result/reference after read-commit, NOT consumption proof.

Exact historical execution identity is required; do not query only latest task
state, which can belong to another generation. Unknown commit must be reconciled
through this read, never by running the handler again. No authentication minted.
"""
    if enabled is not True:
        return None
    if (type(authorized_task_ids) is not frozenset or task_id not in authorized_task_ids
            or type(attempt) is not int or attempt < 1):
        raise ContractError('unauthorized')
    try:
        with ledger.transaction() as tx:
            row = tx.terminal_receipt(event_id)
            if row is None:
                return None
            event, result = decode_terminal(row[1], row[0])
            if ((event.event_id, event.task_id, event.attempt, event.agent_id) !=
                    (event_id, task_id, attempt, verified_agent_id)):
                raise ContractError('unauthorized')
        return TerminalReceipt(event.event_id, event.task_id, event.attempt,
                               event.agent_id, row[0], result)
    except Exception:
        raise ContractError('terminal_read_unavailable') from None


def read_terminal(ledger, **options):
    """Compatible v2 result-only read; never acknowledges consumption."""
    receipt = read_terminal_receipt(ledger, **options)
    return None if receipt is None else receipt.result


def acknowledge_terminal(ledger, *, receipt, verified_agent_id,
                         authorized_task_ids, enabled=False):
    """Explicit SELF-ACK of one exact committed result, never automatic delivery.

    Host must verify current identity and consumption scope independently. Only
    the executing identity may acknowledge here; cross-agent supervision needs
    a separately approved delegation/destination contract. Receipt DTO is NOT
    authority. No handler or dispatcher is invoked, and no implicit retry occurs.
    A lost commit ACK returns reconciliation_required; a later explicit call with
    the SAME receipt can establish duplicate, without reprocessing the result.
    """
    if enabled is not True:
        return ConsumptionAck('disabled')
    try:
        if (type(receipt) is not TerminalReceipt or
                type(authorized_task_ids) is not frozenset or
                receipt.task_id not in authorized_task_ids or
                receipt.agent_id != verified_agent_id):
            raise ValueError()
        TerminalReceipt(receipt.event_id, receipt.task_id, receipt.attempt,
                        receipt.agent_id, receipt.digest, receipt.result)
        with ledger.transaction() as tx:
            row = tx.terminal_receipt(receipt.event_id)
            if row is None:
                raise ValueError()
            event, result = decode_terminal(row[1], row[0])
            actual = TerminalReceipt(event.event_id, event.task_id, event.attempt,
                                     event.agent_id, row[0], result)
            if actual != receipt:
                raise ValueError()
            previous = tx.terminal_consumer(event.event_id)
            if previous is None:
                tx.ack_terminal(event.event_id, event.task_id, row[0], row[1], verified_agent_id)
                status = 'acknowledged'
            elif previous == verified_agent_id:
                status = 'duplicate'
            else:
                raise ValueError()
        return ConsumptionAck(status, acknowledged=True)
    except Exception:
        # No exception/body echo and no assumption that failed ACK rolled back.
        return ConsumptionAck('reconciliation_required', reconciliation_required=True)
