"""Unwired first v2 claim staging. No authority, provider permission or COMMIT.

All writers must share the resource lock. The authenticated caller must validate
current consent, availability/policy and protected evidence, commit this claim,
and reconcile a lost ACK before any provider call. Roll back on EVERY exception.
Conservatively rejects overlap even with this booking's own source; never removes
holds by booking ID. Later revisions, retry and TTL release are unsupported.
"""
from dataclasses import dataclass, fields
from datetime import timedelta
from morpheus_change_evidence import ChangeEvidenceV2, OccupancyEvidenceV2, _label, _digest
from morpheus_change_finalize_v2 import _read, _cas, _BOOK, _RAW, _etag, origin_hook
from nexus_adaptacao.google_shared_occupancy_projection import read_create_occupancy_in_transaction


class ChangeClaimRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class StagedFirstClaim:
    operation_id: str
    # Not a durable claim or permission to call Google.


def stage_first_change_claim_in_transaction(cursor, *, origin, operation_id,
        fingerprint, expected_etag, evidence, enabled=False, max_rows=1000):
    try:
        if enabled is not True:
            raise ValueError()
        reference = origin_hook.canonical_origin_reference(origin)
        _label(operation_id); _digest(fingerprint); _etag(expected_etag)
        if origin.calendar_id.lower() in ('primary','default','personal','principal'):
            raise ValueError()
        if type(evidence) is not ChangeEvidenceV2:
            raise ValueError()
        evidence.__post_init__()
        for item in (evidence.source,evidence.target):
            if item is not None:
                OccupancyEvidenceV2(**{f.name:getattr(item,f.name) for f in fields(item)})
        if evidence.source_booking_revision != 0:
            raise ValueError()
        origin_hook._same_values(tuple(getattr(evidence.source,k) for k in _RAW),
                                 origin_hook._source_values(origin))
        # Original projection checks READ COMMITTED/non-autocommit and obtains
        # the common lock BEFORE its separate bounded reads or our row locks.
        holds = read_create_occupancy_in_transaction(cursor, clinic_id=origin.clinic_id,
            professional_id=origin.professional_id, enabled=True, max_rows=max_rows)
        if evidence.target is not None:
            start = evidence.target.starts-timedelta(seconds=evidence.target.buffer_before_seconds)
            end = evidence.target.ends+timedelta(seconds=evidence.target.buffer_after_seconds)
            if any(h.occupied_start < end and h.occupied_end > start for h in holds):
                raise ValueError()
        identity=(origin.clinic_id,origin.booking_id)
        book, raw = _read(cursor,'bookings','booking',identity,_BOOK)
        expected = dict(calendar=origin.calendar_id,professional=origin.professional_id,
            unit=origin.unit_id,event=origin.event_id,etag=expected_etag,active=True,
            pending=None,revision=0,occupancy_version=2,origin_claim_reference=reference,
            **{f.name:getattr(evidence.source,f.name) for f in fields(evidence.source)})
        for key,value in expected.items():
            origin_hook._same_values((book[key],),(value,))
        # The projection must include this linked active booking and original
        # CREATE hold. Missing/orphan source cannot authorize a first claim.
        if not {'create','booking'} <= {h.lane for h in holds if h.booking_id==origin.booking_id}:
            raise ValueError()
        values=dict(clinic=origin.clinic_id,operation_id=operation_id,booking=origin.booking_id,
            calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
            fingerprint=fingerprint,state='claimed',**evidence.operation_columns())
        cursor.execute('INSERT INTO morpheus_changes_v1.operations ('+','.join(values)+') VALUES ('
            +','.join('%s' for _ in values)+') RETURNING operation_id',tuple(values.values()))
        origin_hook._same_values(cursor.fetchone(),(operation_id,))
        _cas(cursor,'bookings','booking',identity,_BOOK,raw,{'pending':operation_id},'pending',operation_id)
        return StagedFirstClaim(operation_id)
    except Exception:
        raise ChangeClaimRejected('Change claim unavailable; roll back transaction') from None
