"""Unwired first ChangeStore v2 applied transition (revision 0 -> 1).

Trusted host only: authenticate/revalidate the confirmation, claim and provider
result before calling. These DTOs/digests are NOT authority. Requires an already
persisted v2 claim and the shared lock protocol on ALL writers. No claim, provider,
connection, commit, retry, notification or durability assertion is implemented.
The caller MUST roll back its entire transaction on any exception; only its
COMMIT acknowledgement can establish durability. Lost ACK needs read reconciliation.
Later revisions/replay/unknown results deliberately fail closed in this first slice.
"""
from dataclasses import dataclass, fields
import re

from morpheus_change_evidence import ChangeEvidenceV2, OccupancyEvidenceV2, _label, _digest
from nexus_adaptacao import google_create_origin_release as origin_hook
from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key, SHARED_OCCUPANCY_LOCK_SQL


class ChangeFinalizationRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class StagedFirstChange:
    operation_id: str
    revision: int
    # Deliberately no durable/may_notify/authorized flag.


_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,200}"\Z')
_BOOK = origin_hook._BOOK_COLUMNS
_OP = (*origin_hook._OP_COLUMNS, 'fingerprint')
_RAW = ('starts', 'ends', 'service_id', 'buffer_before_seconds',
        'buffer_after_seconds', 'buffer_policy_revision', 'buffer_policy_digest')


def _etag(value):
    if type(value) is not str or not _ETAG.fullmatch(value):
        raise ValueError()


def _read(cursor, table, key, params, columns):
    cursor.execute('SELECT ' + ','.join(columns) + ' FROM morpheus_changes_v1.'
                   + table + ' WHERE clinic=%s AND ' + key + '=%s FOR UPDATE', params)
    row = cursor.fetchone()
    if type(row) not in (tuple, list) or len(row) != len(columns):
        raise ValueError()
    return dict(zip(columns, row)), tuple(row)


def _cas(cursor, table, key, identity, observed_columns, observed, changes, returning, expected):
    # All SQL identifiers are module-owned constants; all values are parameters.
    cursor.execute('UPDATE morpheus_changes_v1.' + table + ' SET '
                   + ','.join(name + '=%s' for name in changes)
                   + ' WHERE clinic=%s AND ' + key + '=%s AND ROW('
                   + ','.join(observed_columns) + ') IS NOT DISTINCT FROM ROW('
                   + ','.join('%s' for _ in observed) + ') RETURNING ' + returning,
                   (*changes.values(), *identity, *observed))
    origin_hook._same_values(cursor.fetchone(), (expected,))


def stage_first_applied_change_in_transaction(cursor, *, origin, operation_id,
        fingerprint, expected_etag, resulting_etag, evidence, enabled=False):
    """Stage operation + booking + event + origin release on ONE caller cursor.

    `resulting_etag=None` is required for cancel; reschedule requires a strong
    quoted ETag. Only confirmed applied results belong here. A return value is
    provisional: the caller still owns rollback/commit and recovery. No nested
    transaction/savepoint hides a failure from that owner.
    """
    try:
        if enabled is not True:
            raise ValueError()
        canonical_origin = origin_hook.canonical_origin_reference(origin)
        _label(operation_id); _digest(fingerprint); _etag(expected_etag)
        if origin.calendar_id.lower() in ('primary', 'default', 'personal', 'principal'):
            raise ValueError()
        if type(evidence) is not ChangeEvidenceV2:
            raise ValueError()
        # Revalidate even frozen instances rather than trusting construction alone.
        evidence.__post_init__()
        for item in (evidence.source, evidence.target):
            if item is not None:
                OccupancyEvidenceV2(**{f.name: getattr(item, f.name) for f in fields(item)})
        if evidence.source_booking_revision != 0:
            raise ValueError()
        origin_hook._same_values(tuple(getattr(evidence.source, k) for k in _RAW),
                                 origin_hook._source_values(origin))
        if evidence.operation == 'reschedule':
            _etag(resulting_etag)
        elif resulting_etag is not None:
            raise ValueError()
        if cursor.connection.autocommit is not False:
            raise ValueError()
        cursor.execute('SHOW transaction_isolation')
        if cursor.fetchone() != ('read committed',):
            raise ValueError()
        cursor.execute(SHARED_OCCUPANCY_LOCK_SQL,
                       (occupancy_lock_key(origin.clinic_id, origin.professional_id),))
        identity = (origin.clinic_id, origin.booking_id)
        book, book_raw = _read(cursor, 'bookings', 'booking', identity, _BOOK)
        op_identity = (origin.clinic_id, operation_id)
        op, op_raw = _read(cursor, 'operations', 'operation_id', op_identity, _OP)
        expected_book = dict(calendar=origin.calendar_id, professional=origin.professional_id,
            unit=origin.unit_id, event=origin.event_id, etag=expected_etag, active=True,
            pending=operation_id, revision=0, occupancy_version=2,
            origin_claim_reference=canonical_origin,
            **{f.name: getattr(evidence.source, f.name) for f in fields(evidence.source)})
        for key, value in expected_book.items():
            origin_hook._same_values((book[key],), (value,))
        if op['state'] not in ('claimed', 'unknown'):
            raise ValueError()
        expected_op = dict(booking=origin.booking_id, calendar=origin.calendar_id,
            professional=origin.professional_id, unit=origin.unit_id, fingerprint=fingerprint,
            **evidence.operation_columns())
        for key, value in expected_op.items():
            origin_hook._same_values((op[key],), (value,))
        _cas(cursor, 'operations', 'operation_id', op_identity, _OP, op_raw,
             {'state': 'applied'}, 'state', 'applied')
        changes = dict(pending=None, revision=1)
        if evidence.operation == 'cancel':
            changes['active'] = False  # Keep historical source ETag/interval/digest.
        else:
            changes.update({f.name: getattr(evidence.target, f.name) for f in fields(evidence.target)})
            changes['etag'] = resulting_etag
        _cas(cursor, 'bookings', 'booking', identity, _BOOK, book_raw, changes, 'revision', 1)
        result_digest = evidence.target.occupancy_digest if evidence.target else None
        event_values = (origin.clinic_id, operation_id, origin.booking_id, 1, origin.event_id,
                        resulting_etag, 0, evidence.source.occupancy_digest,
                        result_digest, evidence.occupancy_fingerprint)
        cursor.execute('INSERT INTO morpheus_changes_v1.applied_events '
            '(clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,'
            'source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING revision', event_values)
        origin_hook._same_values(cursor.fetchone(), (1,))
        release = origin_hook.CreateOriginReleaseV1(operation_id, 0, 1,
            evidence.source.occupancy_digest, result_digest, evidence.occupancy_fingerprint,
            origin.event_id, resulting_etag,
            'cancelled' if evidence.operation == 'cancel' else 'rescheduled')
        result = origin_hook.release_create_origin_hold_in_transaction(
            cursor, origin=origin, release=release)
        if result.changed is not True:
            raise ValueError()
        return StagedFirstChange(operation_id, 1)
    except Exception:
        raise ChangeFinalizationRejected('Change finalization unavailable; roll back transaction') from None
