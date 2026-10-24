"""Test-only consumer of pre-existing confirmed PR65 claim rows; never a producer.

No factory, connection, migration, identity issuer, retry or outbox is installed.
The host must independently authenticate an execution and verify current policy;
its verifier must not derive authority from the command. This adapter is gated to
an isolated CREATE-only laboratory: Morpheus's change reservations do not share
this exclusion boundary. Neither this code nor its DBAPI tests prove real PG
concurrency, production authority or WhatsApp integration.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

from .google_create_booking import ConfirmedCreate


class ClaimCommitUncertain(RuntimeError):
    """Claim may have committed: unavailable, never a known booking conflict."""


@dataclass(frozen=True, repr=False)
class VerifiedCreateExecution:
    """External verifier result, not an issued capability or caller assertion."""
    clinic_id: str
    confirmation_ref: str
    command_sha256: str
    execution_id: str
    fence: int
    policy_version: str
    expires_at: datetime
    authorized: bool = False


def _instant(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Invalid instant')
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _label(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(character) <= 126 for character in value))


def _canonical(command):
    from .calendar_write_candidate import WriteIntent
    if type(command) is not ConfirmedCreate or type(command.intent) is not WriteIntent:
        raise ValueError('Invalid command')
    intent = command.intent
    labels = ('operator_id', 'patient_ref', 'google_account', 'service_id',
              'slot_id', 'time_zone', 'schedule_version', 'confirmation_ref',
              'idempotency_key')
    fields = {name: getattr(command, name) for name in labels}
    fields.update({name: getattr(intent, name) for name in
                   ('clinic_id', 'calendar_id', 'professional_id', 'unit_id',
                    'booking_id', 'operation_id', 'operation')})
    if not all(_label(value) for value in fields.values()):
        raise ValueError('Invalid command')
    if intent.operation != 'create' or intent.expected_etag is not None:
        raise ValueError('Invalid operation')
    ZoneInfo(command.time_zone)
    fields.update(start=_instant(intent.start), end=_instant(intent.end),
                  expected_etag=None, schema_version=2)
    if not 0 < (intent.end.astimezone(timezone.utc) -
                intent.start.astimezone(timezone.utc)).total_seconds() <= 86400:
        raise ValueError('Invalid duration')
    return json.dumps(fields, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


_COLUMNS = '''schema_version, confirmation_json, confirmation_ref,
    professional_id, starts_at, ends_at, buffer_before_seconds,
    buffer_after_seconds, execution_id, execution_fence, policy_version,
    execution_expires_at, state, event_id, slot_key'''


class TestOnlyConfirmedCreateOwner:
    """Extend PR65's one claim table; require a separately committed producer.

    connect must return a fresh exclusive non-autocommit DBAPI connection with
    bounded statement/lock timeouts. verify_execution() takes NO command/input;
    it authenticates the host execution and reads current delegation/policy.
    A producer must follow the version-2 schema/exclusion contract. Legacy rows
    fail closed, rather than pretending an unknown interval has no occupancy.
    """
    def __init__(self, *, connect, verify_execution, clock, enabled=False,
                 isolated_create_only_lab=False):
        if (not all(callable(value) for value in (connect, verify_execution, clock))
                or type(enabled) is not bool or type(isolated_create_only_lab) is not bool):
            raise ValueError('Explicit laboratory dependencies required')
        self._connect = connect
        self._verify = verify_execution
        self._clock = clock
        self._enabled = enabled and isolated_create_only_lab

    def _execution(self, command, canonical):
        execution = self._verify()
        now = self._clock()
        if (type(execution) is not VerifiedCreateExecution
                or execution.authorized is not True
                or not all(_label(value) for value in
                           (execution.execution_id, execution.policy_version))
                or type(execution.fence) is not int or execution.fence < 1
                or execution.clinic_id != command.intent.clinic_id
                or execution.confirmation_ref != command.confirmation_ref
                or execution.command_sha256 != hashlib.sha256(canonical.encode()).hexdigest()
                or _instant(now) >= _instant(execution.expires_at)):
            raise ValueError('Execution unavailable')
        return execution

    def _run(self, command, action, state=None, event_id=None):
        if not self._enabled:
            return False
        connection = None
        committing = False
        try:
            canonical = _canonical(command)
            execution = self._execution(command, canonical)
            intent = command.intent
            if action == 'finalize' and (state not in ('applied', 'unknown', 'conflict', 'rejected')
                    or (state == 'applied' and event_id != intent.event_id)
                    or (state != 'applied' and event_id is not None)):
                return False
            connection = self._connect()
            if connection.autocommit is not False:
                raise ValueError('Transaction required')
            with connection.cursor() as cursor:
                # Every v2 producer/consumer uses this same resource identity;
                # the producer must participate before any occupancy insertion.
                lock_key = json.dumps(('nexus-confirmed-create-v2', intent.clinic_id,
                                       intent.professional_id), separators=(',', ':'))
                cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (lock_key,))
                cursor.execute('''SELECT 1 FROM trinity_test_booking_claim
                    WHERE clinic_id=%s AND schema_version IS DISTINCT FROM 2 LIMIT 1''',
                    (intent.clinic_id,))
                if cursor.fetchone() is not None:
                    return False
                cursor.execute(f'''SELECT {_COLUMNS} FROM trinity_test_booking_claim
                    WHERE clinic_id=%s AND booking_id=%s FOR UPDATE''',
                    (intent.clinic_id, intent.booking_id))
                row = cursor.fetchone()
                if row is None or len(row) != 15:
                    return False
                (version, stored, confirmation, professional, starts, ends, before,
                 after, worker, fence, policy, expiry, current, previous_event, slot_key) = row
                if (type(version) is not int or version != 2 or stored != canonical
                        or confirmation != command.confirmation_ref
                        or professional != intent.professional_id
                        or _instant(starts) != _instant(intent.start)
                        or _instant(ends) != _instant(intent.end)
                        or any(type(value) is not int or not 0 <= value <= 86400
                               for value in (before, after))
                        or type(fence) is not int
                        or (worker, fence, policy, _instant(expiry)) !=
                           (execution.execution_id, execution.fence,
                            execution.policy_version, _instant(execution.expires_at))
                        or slot_key != command.idempotency_key
                        or current != ('confirmed' if action == 'claim' else 'claimed')
                        or previous_event is not None):
                    return False
                cursor.execute('''SELECT 1 FROM trinity_test_booking_claim
                    WHERE clinic_id=%s AND professional_id=%s AND booking_id<>%s
                    AND starts_at - buffer_before_seconds * INTERVAL '1 second'
                        < %s + %s * INTERVAL '1 second'
                    AND ends_at + buffer_after_seconds * INTERVAL '1 second'
                        > %s - %s * INTERVAL '1 second' LIMIT 1''',
                    (intent.clinic_id, intent.professional_id, intent.booking_id,
                     intent.end, after, intent.start, before))
                if cursor.fetchone() is not None:
                    return False
                # Recheck after blocking DB work; snapshots are not atomic leases.
                if self._execution(command, canonical) != execution:
                    return False
                if action == 'check':
                    return True
                next_state = 'claimed' if action == 'claim' else state
                cursor.execute('''UPDATE trinity_test_booking_claim SET state=%s,
                    event_id=%s, updated_at=CLOCK_TIMESTAMP()
                    WHERE clinic_id=%s AND booking_id=%s AND schema_version=2
                    AND confirmation_json=%s AND state=%s AND execution_id=%s
                    AND execution_fence=%s AND policy_version=%s
                    AND execution_expires_at=%s AND execution_expires_at>CLOCK_TIMESTAMP()
                    RETURNING booking_id''',
                    (next_state, event_id, intent.clinic_id, intent.booking_id,
                     canonical, current, execution.execution_id, execution.fence,
                     execution.policy_version, execution.expires_at))
                if cursor.fetchone() != (intent.booking_id,):
                    return False
            committing = True
            connection.commit()
            return True
        except Exception:
            # PR65 maps False from claim to a known conflict. A lost commit ACK
            # is NOT conflict: propagate a fixed error to the outer unavailable
            # boundary before any provider call. Finalization False maps unknown.
            if action == 'claim' and committing:
                raise ClaimCommitUncertain('Confirmed claim unavailable') from None
            return False
        finally:
            if connection is not None:
                try:
                    connection.rollback()
                except Exception:
                    pass
                try:
                    connection.close()
                except Exception:
                    pass

    def claim_confirmed(self, command):
        return self._run(command, 'claim')

    def still_claimed(self, command):
        return self._run(command, 'check')

    def finalize_confirmed(self, command, state, event_id):
        return self._run(command, 'finalize', state, event_id)
