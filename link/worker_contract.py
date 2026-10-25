"""Worker event boundary; no queue, transport, claim or task execution.

Call only behind an authenticated transport and a transactional durable ledger.
The coordinator owns lease grants/recovery and task authorization.
"""
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import re
from typing import Callable, ContextManager, Protocol


MAX_EVENT_BYTES = 2048


class ContractError(ValueError):
    """Fixed safe reason code; never includes the received payload."""


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}", value):
        raise ContractError("invalid_identifier")


def _integer(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ContractError("invalid_integer")


@dataclass(frozen=True)
class WorkerEvent:
    task_id: str
    agent_id: str
    event_id: str
    lease_until: int
    attempt: int
    timestamp: int
    status: str

    def __post_init__(self):
        for value in (self.task_id, self.agent_id, self.event_id):
            _identifier(value)
        for value in (self.lease_until, self.attempt, self.timestamp):
            _integer(value)
        if self.status not in ("running", "heartbeat", "succeeded", "failed"):
            raise ContractError("invalid_status")

    def digest(self):
        raw = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def decode_worker_event(raw: bytes) -> WorkerEvent:
    """Decode one bounded UTF-8 JSON envelope, NOT authenticate its sender.

    Seven flat fields fit well below 2 KiB with the existing 160-character IDs.
    This wire-format resource bound is not a claim/priority/retry policy.
    Reuse WorkerEvent validation; never include input in rejection messages.
    """
    if type(raw) is not bytes:
        raise ContractError("invalid_body_type")
    if not raw or len(raw) > MAX_EVENT_BYTES:
        raise ContractError("invalid_body_size")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ContractError("duplicate_field")
            result[key] = value
        return result

    def reject_constant(_value):
        raise ContractError("invalid_json_constant")

    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ContractError("invalid_json") from None
    fields = {"task_id", "agent_id", "event_id", "lease_until", "attempt",
              "timestamp", "status"}
    if type(body) is not dict or body.keys() != fields:
        raise ContractError("invalid_fields")
    return WorkerEvent(**body)


@dataclass(frozen=True)
class Lease:
    """Authoritative coordinator snapshot, NOT accepted from a worker body."""
    task_id: str
    agent_id: str
    attempt: int
    lease_until: int
    status: str = "claimed"
    last_timestamp: int = 0

    def __post_init__(self):
        _identifier(self.task_id)
        _identifier(self.agent_id)
        _integer(self.attempt)
        _integer(self.lease_until)
        if self.status not in ("claimed", "running", "succeeded", "failed"):
            raise ContractError("invalid_lease_status")
        if type(self.last_timestamp) is not int or not 0 <= self.last_timestamp < 2**63:
            raise ContractError("invalid_timestamp")


class Transaction(Protocol):
    def receipt(self, event_id: str) -> str | None:
        """Return globally unique event digest, durable across restarts."""
        ...

    def lease(self, task_id: str) -> Lease | None: ...

    def record(self, event: WorkerEvent, lease: Lease) -> None:
        """Atomically persist next lease and event ID/digest; never execute work."""
        ...


class Ledger(Protocol):
    def transaction(self) -> ContextManager[Transaction]:
        """Serialize lease grants/recovery AND events; rollback on any error.

        Lease reads must acquire/retain the lock shared with grants/recovery.
        Linearization is the clock sample AFTER all potentially blocking reads;
        keep the lease locked through record/commit. Must commit before normal
        exit. This contract checks expiry at linearization, NOT at commit time.
        Adapters requiring validity through commit must enforce that separately.
        No default in-memory implementation.
        """
        ...


def apply_event(ledger: Ledger, event: WorkerEvent, *, verified_agent_id: str,
                authorized_task_ids: frozenset[str], clock: Callable[[], int],
                max_lease_seconds: int = 120, max_clock_skew: int = 30) -> str:
    """Return 'accepted' or 'duplicate', neither of which executes a task.

    verified_agent_id and authorized_task_ids MUST come from trusted transport /
    coordinator authorization, never from request fields. This is not login.
    clock returns server Unix UTC seconds, sampled AFTER receipt/lease reads
    acquire their locks. Heartbeats may renew only a LIVE lease at that point.
    """
    _identifier(verified_agent_id)
    _integer(max_lease_seconds)
    if type(max_clock_skew) is not int or max_clock_skew < 0:
        raise ContractError("invalid_clock_policy")
    if event.agent_id != verified_agent_id or event.task_id not in authorized_task_ids:
        raise ContractError("unauthorized")
    with ledger.transaction() as tx:
        receipt = tx.receipt(event.event_id)
        if receipt is not None:
            if receipt != event.digest():
                raise ContractError("event_id_conflict")
            return "duplicate"
        lease = tx.lease(event.task_id)
        if lease is None:
            raise ContractError("unknown_task")
        now = clock()
        _integer(now)
        if (lease.agent_id, lease.attempt) != (event.agent_id, event.attempt):
            raise ContractError("stale_owner")
        if now >= lease.lease_until:
            raise ContractError("lease_expired")
        if lease.status in ("succeeded", "failed"):
            raise ContractError("terminal_task")
        if not now - max_clock_skew <= event.timestamp <= now + max_clock_skew:
            raise ContractError("clock_skew")
        if event.timestamp < lease.last_timestamp:
            raise ContractError("stale_event")
        if event.status == "heartbeat":
            if lease.status != "running":
                raise ContractError("not_running")
            if not lease.lease_until <= event.lease_until <= now + max_lease_seconds:
                raise ContractError("invalid_renewal")
            status = "running"
        else:
            if event.lease_until != lease.lease_until:
                raise ContractError("lease_mismatch")
            if event.status == "running" and lease.status != "claimed":
                raise ContractError("already_running")
            if event.status in ("succeeded", "failed") and lease.status != "running":
                raise ContractError("not_running")
            status = event.status
        tx.record(event, replace(lease, lease_until=event.lease_until,
                                last_timestamp=event.timestamp, status=status))
    return "accepted"
