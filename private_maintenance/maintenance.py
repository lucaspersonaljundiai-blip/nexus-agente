"""Offline-reviewed orchestration core. NO production adapters or CLI.

Ports are trusted administrative infrastructure, not HTTP/request callbacks.
No flag/receipt supplied by an end user proves quiescence or authorization.
The pause port MUST establish durable admission fencing across all producers,
drain in-flight provider calls, reconcile pending/unknown journal effects, and
exclude concurrent enrollment/admin maintenance. It remains held across process
crashes and all outcomes below. This module NEVER resumes a supervisor.
No automatic retry/recovery is provided. READ renewal port is NOT implemented.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta


@dataclass(frozen=True, repr=False)
class Policy:
    # Exact protected DB row, already decrypted/validated by trusted adapter.
    binding_hash: bytes
    revision: int
    valid_until: datetime
    write_enrollment_authorized: bool
    clinic_write_consented: bool
    create_authorized: bool
    paused: bool
    revoked: bool
    refresh_authorized: bool
    key_id: str
    nonce: bytes
    ciphertext: bytes

    cancel_authorized: object = None
    reschedule_authorized: object = None

    def columns(self):
        flags=(self.cancel_authorized,self.reschedule_authorized)
        if flags==(None,None):return COLUMNS
        if any(type(v) is not bool for v in flags):raise ValueError('Exact change policy flags required')
        return COLUMNS+('cancel_authorized','reschedule_authorized')

    def values(self):
        return tuple(getattr(self, name) for name in self.columns())


COLUMNS = ('revision', 'valid_until', 'write_enrollment_authorized',
           'clinic_write_consented', 'create_authorized', 'paused', 'revoked',
           'refresh_authorized', 'key_id', 'nonce', 'ciphertext')


def cas_statement(expected, *, enable):
    """Pure SQL builder; does not execute, commit, obtain authority or pause.

    Must execute in trusted adapter's protected maintenance transaction with
    validated principal/custody, current DB time and exclusive fence. RETURNING
    must produce exactly one row and commit must be acknowledged before advance.
    Preserve payload, binding, references, expiry, grants and ACLs exactly.
    Existing validated trigger advances revision; never reset to the old value.
    """
    if type(expected) is not Policy or type(enable) is not bool:
        raise ValueError('Exact policy required')
    if type(expected.create_authorized) is not bool or expected.create_authorized == enable:
        raise ValueError('Policy transition required')
    predicates = ' AND '.join(name + '=%s' for name in expected.columns())
    sql = ("UPDATE nexus_google_write_policy_v1.policies SET create_authorized=%s "
           'WHERE binding_hash=%s AND ' + predicates +
           ' RETURNING ' + ','.join(expected.columns()))
    return sql, (enable, expected.binding_hash, *expected.values())


@dataclass(frozen=True, repr=False)
class Credential:
    # Adapter must inspect/decrypt current stored state; no raw token in DTO.
    identity: tuple = field(repr=False)  # exact account/client/binding/scope/ref
    expires_at: datetime
    lock_absent: bool


@dataclass(frozen=True)
class Result:
    status: str
    stage: str
    # Always true: automatic unpause is deliberately outside this operation.
    supervisor_must_remain_paused: bool = True
    category: str = ""
    reason: str = ""


def _aware(now):
    if type(now) is not datetime or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Aware trusted clock required')
    return now


def _policy_ok(p, now):
    if (type(p) is not Policy or type(p.revision) is not int or p.revision < 1
            or not 32 == len(p.binding_hash)
            or not _aware(now) + timedelta(seconds=60) < _aware(p.valid_until)
            or p.write_enrollment_authorized is not True
            or p.clinic_write_consented is not True or p.refresh_authorized is not True
            or p.paused is not False or p.revoked is not False):
        raise ValueError('Maintenance authority unavailable')


def _transition(previous, current, enable):
    if (type(current) is not Policy or type(current.revision) is not int
            or current.revision <= previous.revision
            or current != replace(previous, revision=current.revision, create_authorized=enable)):
        raise ValueError('Unexpected policy transition')


def maintain(ports, *, early_refresh=None, keep_create_disabled=False):
    """One attempt through reviewed adapters; no new permissions or auto-resume.

    Ports contract:
      pause_and_drain() -> opaque exclusive durable fence (real, not a boolean)
      assert_quiescent(fence) -> revalidate ownership/drain or raise
      inspect_policy(fence) -> fully bound/decrypted/custody-checked Policy
      inspect_credentials(fence) -> {'read': Credential, 'write': Credential}
      cas_create(fence, expected, enable) -> acknowledged & reread Policy
      renew_once(fence, kind) -> exact committed status; no internal retries
      now() -> aware authoritative time
    Adapters and their operational authorization must be separately reviewed.
    No exception message is returned; it might contain secrets.
    """
    stage = 'pause_and_drain'
    try:
        if type(keep_create_disabled) is not bool:
            raise PermissionError('Explicit CREATE mode required')
        fence = ports.pause_and_drain()
        ports.assert_quiescent(fence)
        stage = 'precheck'
        start = _aware(ports.now())
        original = ports.inspect_policy(fence)
        _policy_ok(original, start)
        if early_refresh is not None:
            from finite_refresh import FiniteRefreshApproval
            if type(early_refresh) is not FiniteRefreshApproval:raise PermissionError('Exact finite approval required')
            early_refresh.check(start,policy=original)
        if original.create_authorized is not (not keep_create_disabled):
            raise ValueError('Expected existing CREATE policy')
        initial = ports.inspect_credentials(fence)
        if type(initial) is not dict or set(initial) != {'read', 'write'}:
            raise ValueError('Both credential profiles required')
        for c in initial.values():
            if (type(c) is not Credential or type(c.identity) is not tuple or not c.identity
                    or c.lock_absent is not True):
                raise ValueError('Exact unlocked credential required')
            _aware(c.expires_at)
        # READ already accepts the 2-minute margin. WRITE remains expired-only;
        # do not broaden it or busy-wait while holding a transaction.
        needed = [k for k in ('read', 'write')
                  if initial[k].expires_at <= start + (timedelta(seconds=180) if early_refresh is not None
                      else timedelta(minutes=2) if k=='read' else timedelta())]
        if early_refresh is None and start < initial['write'].expires_at <= start + timedelta(minutes=2):
            return Result('WAIT_EXPIRY_OR_REVIEWED_EARLY_REFRESH', stage)
        if not needed:
            return Result('NO_RENEWAL_NEEDED_CREATE_DISABLED' if keep_create_disabled else 'NO_RENEWAL_NEEDED_PAUSED', stage)
        ports.assert_quiescent(fence)
        stage = 'disable_create_cas'
        if keep_create_disabled:
            disabled = original  # Already blocked; never enable merely to renew.
        else:
            disabled = ports.cas_create(fence, original, False)
            _transition(original, disabled, False)
        for kind in needed:
            stage = 'renew_' + kind
            ports.assert_quiescent(fence)
            current = ports.inspect_policy(fence)
            now = _aware(ports.now())
            if now < start or current != disabled:
                raise ValueError('Policy changed')
            _policy_ok(current, now)
            if early_refresh is not None:early_refresh.check(now,policy=current)
            status = ports.renew_once(fence, kind)
            if status != 'COMMITTED_EXACT_' + kind.upper() + '_RENEWAL':
                from safe_diagnostics import safe_fields
                details=safe_fields({'category':status,'reason':getattr(ports,'failure_reason','')})
                return Result('RECONCILIATION_REQUIRED_NO_RETRY', stage, **details)
            # Verify this result before allowing a second profile's exchange.
            ports.assert_quiescent(fence)
            checked = _aware(ports.now())
            observed = ports.inspect_credentials(fence)
            c = observed[kind]
            if (checked < now or type(c) is not Credential
                    or c.identity != initial[kind].identity or c.lock_absent is not True
                    or _aware(c.expires_at) <= checked + timedelta(seconds=180 if early_refresh is not None else 120)):
                raise ValueError('Credential state not reconciled')
        stage = 'verify_both'
        ports.assert_quiescent(fence)
        now = _aware(ports.now())
        if now < start or ports.inspect_policy(fence) != disabled:
            raise ValueError('Policy changed')
        _policy_ok(disabled, now)
        if early_refresh is not None:early_refresh.check(now,policy=disabled)
        final = ports.inspect_credentials(fence)
        if type(final) is not dict or set(final) != set(initial):
            raise ValueError('Both credential profiles required')
        for kind, c in final.items():
            if (type(c) is not Credential or c.identity != initial[kind].identity
                    or c.lock_absent is not True
                    or _aware(c.expires_at) <= now + timedelta(seconds=180 if early_refresh is not None else 120)):
                raise ValueError('Credential state not reconciled')
        if keep_create_disabled:
            # Final metadata above confirms both committed renewals and unchanged
            # blocked policy. No CREATE CAS, readiness or admission release here.
            ports.assert_quiescent(fence)
            if ports.inspect_policy(fence) != original:
                raise ValueError('Blocked policy changed')
            return Result('RENEWED_CREATE_DISABLED', stage)
        stage = 'restore_create_cas'
        ports.assert_quiescent(fence)
        restored = ports.cas_create(fence, disabled, True)
        _transition(disabled, restored, True)
        stage = 'verify_restore'
        ports.assert_quiescent(fence)
        if ports.inspect_policy(fence) != restored:
            raise ValueError('Restore not reconciled')
        finished = _aware(ports.now())
        if finished < now:raise ValueError('Clock moved backwards')
        _policy_ok(restored, finished)
        if early_refresh is not None:early_refresh.check(finished,policy=restored)
        return Result('RENEWED_CREATE_RESTORED_PAUSED', stage)
    except Exception as exc:
        # In particular: no finally restore, lock deletion, provider retry or
        # automatic resume. CAS commit ambiguity requires fresh private reads.
        from safe_diagnostics import reason
        return Result('RECONCILIATION_REQUIRED_NO_RETRY', stage, reason=reason(exc))
