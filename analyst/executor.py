"""Default-off synchronous bridge for one explicitly supplied LOCAL handler.

NOT a model/DOT/Work executor, sandbox, scheduler, authentication or lease issuer.
The trusted host supplies an authenticated principal/scope, coordinator task and
existing lease, and a real transactional ledger. Strings/DTOs do not prove this.
Handler MUST be a bounded local operation without external effects; Python cannot
certify an arbitrary callable's purity. No default handler or transport exists.

A known running commit precedes invocation. Replays/unknown commits never invoke
again. Fresh checks are snapshots, NOT a lease guarantee while the handler runs.
Legacy mode stores only status. Opt-in persist_result stores a strict LocalResult
in the same ledger receipt/transaction as terminal status; no arbitrary output. A process
crash or terminal commit uncertainty requires reconciliation, not re-execution.
"""
from dataclasses import dataclass, replace
from link.worker_contract import apply_event
from analyst.task_interface import AnalystProfile, AnalystTask, prepare_event
from link.worker_contract import Lease
from link.terminal_result import LocalResult, apply_terminal


@dataclass(frozen=True)
class ExecutionOutcome:
    status: str
    handler_called: bool = False
    terminal_recorded: bool = False
    reconciliation_required: bool = False
    retry_allowed: bool = False
    result: LocalResult | None = None


def execute_local(*, profile, task, lease, verified_agent_id, authorized_task_ids,
                  ledger, handler, clock, start_event_id, terminal_event_id,
                  enabled=False, persist_result=False):
    """Call only after durable running ACK; optionally return committed enum result.

    Host must authorize this exact task/activity and handler independently of
    payload fields. This entry point is private and must not be mounted directly.
    Reuse event IDs for reconciliation; changing IDs never authorizes a retry.
    """
    if enabled is not True:
        return ExecutionOutcome('disabled')
    called = False
    try:
        if (type(profile) is not AnalystProfile or type(task) is not AnalystTask
                or type(lease) is not Lease or type(authorized_task_ids) is not frozenset
                or not callable(handler) or not callable(clock)
                or start_event_id == terminal_event_id or type(persist_result) is not bool):
            raise ValueError()
        def now_after(previous=0):
            now = clock()
            if type(now) is not int or not previous <= now < 2**63 or now <= 0:
                raise ValueError()
            return now
        # Reject unsupported result storage BEFORE claim/handler. Missing schema
        # also fails closed here, never silently falls back to status-only mode.
        if persist_result:
            with ledger.transaction() as tx:
                if not callable(getattr(tx, "record_terminal", None)):
                    raise ValueError()
                if tx.terminal_receipt(terminal_event_id) is not None:
                    raise ValueError()
        started_at = now_after()
        args = dict(verified_agent_id=verified_agent_id,
                    authorized_task_ids=authorized_task_ids)
        start = prepare_event(profile, task, lease, **args, event_id=start_event_id,
                              timestamp=started_at, status='running')
        if apply_event(ledger, start, **args, clock=lambda: now_after(started_at)) != 'accepted':
            return ExecutionOutcome('reconciliation_required', reconciliation_required=True)
        # Revalidate after the running commit, and after this read's commit too.
        expected = replace(lease, status='running', last_timestamp=started_at)
        with ledger.transaction() as tx:
            if tx.lease(task.task_id) != expected or tx.receipt(start_event_id) != start.digest():
                raise ValueError()
            checked_at = now_after(started_at)
            if checked_at >= lease.lease_until:
                raise ValueError()
        before = now_after(checked_at)
        if before >= lease.lease_until:
            raise ValueError()
        # Repeat existing scope/profile validation immediately before invocation.
        prepare_event(profile, task, lease, **args, event_id=start_event_id,
                      timestamp=started_at, status='running')
        called = True
        status = 'succeeded'
        result = None
        try:
            output = handler(task)
            if persist_result:
                result = output if type(output) is LocalResult else LocalResult('invalid_result')
                status = result.status
        except Exception:
            status = 'failed'  # execution failure does NOT imply safe retry
            if persist_result: result = LocalResult('handler_failed')
        after = now_after(before)
        terminal = prepare_event(profile, task, lease, **args,
            event_id=terminal_event_id, timestamp=after, status=status)
        recorded = (apply_terminal(ledger, terminal, result, **args,
                    clock=lambda: now_after(after)) if persist_result else
                    apply_event(ledger, terminal, **args, clock=lambda: now_after(after)))
        if recorded != 'accepted':
            raise ValueError()
        return ExecutionOutcome(status, handler_called=True, terminal_recorded=True, result=result)
    except Exception:
        # Do not expose a handler/DB exception or infer rollback from a lost ACK.
        return ExecutionOutcome('reconciliation_required', handler_called=called,
                                reconciliation_required=True)
