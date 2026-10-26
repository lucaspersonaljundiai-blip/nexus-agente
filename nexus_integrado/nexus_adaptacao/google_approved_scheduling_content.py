"""Typed explicit approved scheduling content; no authority or rule execution.

Every field must be supplied for a v2 approval. Empty collections are deliberate
values, not defaults. In particular permitted_service_ids retains the existing
engine's empty-set semantics; this module does not interpret eligibility.
Candidate end is a CAPACITY/WINDOW bound, never a booked event end. No starts,
hours, recurrences, preferences, appointments or consent are generated.

Seconds are preserved exactly. Strict seconds-to-minutes/domain conversion is
owned by the separate Morpheus adapter; fractional-minute buffers are not rounded
or rejected here merely because a future engine cannot represent them.
"""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


MAX_SCHEDULING_CANONICAL_BYTES = 512000


def _canonical_size(value):
    return len(json.dumps(value, sort_keys=True, separators=(',', ':'),
                          ensure_ascii=True, allow_nan=False).encode('utf-8'))


@dataclass(frozen=True)
class ApprovedCandidateContent:
    slot_id: str
    start: datetime
    end: datetime
    resource_ids: frozenset[str]
    status: str


@dataclass(frozen=True)
class ApprovedSchedulingContent:
    specialty: str
    required_resources: frozenset[str]
    minimum_notice_minutes: int
    first_visit_allowed: bool
    requires_human_approval: bool
    practitioner_specialties: frozenset[str]
    practitioner_permitted_service_ids: frozenset[str]
    practitioner_active: bool
    period_start: datetime
    period_end: datetime
    candidates: tuple[ApprovedCandidateContent, ...]


def _label(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(c) <= 126 for c in value))


def _utc(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Explicit aware scheduling time required')
    return value.astimezone(timezone.utc)


def _instant(value):
    return _utc(value).isoformat(timespec='microseconds')


def _labels(value):
    if (type(value) is not frozenset or len(value) > 128
            or any(not _label(item) for item in value)):
        raise ValueError('Explicit bounded immutable identifiers required')
    return sorted(value)


def scheduling_data(value, *, duration_minutes, buffer_before_seconds, buffer_after_seconds):
    """Canonical content only; validity does NOT approve it or establish slots."""
    if type(value) is not ApprovedSchedulingContent:
        raise ValueError('Explicit scheduling content required')
    for number, low, high in ((duration_minutes, 1, 1440),
            (buffer_before_seconds, 0, 86400), (buffer_after_seconds, 0, 86400),
            (value.minimum_notice_minutes, 0, 2147483647)):
        if type(number) is not int or not low <= number <= high:
            raise ValueError('Invalid scheduling interval')
    if (not _label(value.specialty)
            or any(type(flag) is not bool for flag in (value.first_visit_allowed,
                value.requires_human_approval, value.practitioner_active))
            or type(value.candidates) is not tuple or len(value.candidates) > 1000):
        raise ValueError('Invalid explicit scheduling content')
    start, end = _utc(value.period_start), _utc(value.period_end)
    if not start < end or end-start > timedelta(days=46):
        raise ValueError('Invalid explicit scheduling coverage')
    material = dict(specialty=value.specialty, required_resources=_labels(value.required_resources),
        minimum_notice_minutes=value.minimum_notice_minutes, first_visit_allowed=value.first_visit_allowed,
        requires_human_approval=value.requires_human_approval,
        practitioner_specialties=_labels(value.practitioner_specialties),
        practitioner_permitted_service_ids=_labels(value.practitioner_permitted_service_ids),
        practitioner_active=value.practitioner_active, period_start=_instant(start), period_end=_instant(end),
        candidates=[])
    # Count exact canonical bytes incrementally: stop BEFORE constructing a
    # potentially tens-of-megabytes aggregate list/JSON. Each item is bounded.
    aggregate_bytes = _canonical_size(material)
    if aggregate_bytes > MAX_SCHEDULING_CANONICAL_BYTES:
        raise ValueError('Scheduling content exceeds aggregate limit')
    candidates, seen = [], set()
    for candidate in value.candidates:
        if (type(candidate) is not ApprovedCandidateContent or not _label(candidate.slot_id)
                or candidate.slot_id in seen or not _label(candidate.status)):
            raise ValueError('Invalid or duplicate candidate')
        seen.add(candidate.slot_id)
        begins, capacity_end = _utc(candidate.start), _utc(candidate.end)
        protected_start = begins - timedelta(seconds=buffer_before_seconds)
        protected_end = begins + timedelta(seconds=duration_minutes*60 + buffer_after_seconds)
        if not start <= protected_start <= begins < protected_end <= capacity_end <= end:
            raise ValueError('Candidate capacity or coverage is insufficient')
        item = dict(slot_id=candidate.slot_id, start=_instant(begins),
            end=_instant(capacity_end), resource_ids=_labels(candidate.resource_ids), status=candidate.status)
        aggregate_bytes += _canonical_size(item) + (1 if candidates else 0)
        if aggregate_bytes > MAX_SCHEDULING_CANONICAL_BYTES:
            raise ValueError('Scheduling content exceeds aggregate limit')
        candidates.append(item)
    material['candidates'] = candidates
    return material


def scheduling_from_data(data):
    """Strict decoding, no missing-field fallback; caller revalidates full bounds."""
    if type(data) is not dict or set(data) != set(ApprovedSchedulingContent.__dataclass_fields__):
        raise ValueError('Incomplete scheduling content')
    values = dict(data)
    for name in ('required_resources', 'practitioner_specialties', 'practitioner_permitted_service_ids'):
        items = values[name]
        if (type(items) is not list or len(items) > 128
                or any(not _label(v) for v in items) or len(set(items)) != len(items)):
            raise ValueError('Invalid scheduling identifiers')
        values[name] = frozenset(items)
    for name in ('period_start', 'period_end'):
        if type(values[name]) is not str:
            raise ValueError('Invalid scheduling time')
        values[name] = datetime.fromisoformat(values[name])
    items = values['candidates']
    if type(items) is not list or len(items) > 1000:
        raise ValueError('Invalid candidates')
    candidates = []
    for item in items:
        if type(item) is not dict or set(item) != set(ApprovedCandidateContent.__dataclass_fields__):
            raise ValueError('Incomplete candidate')
        row = dict(item)
        resources = row['resource_ids']
        if (type(resources) is not list or len(resources) > 128
                or any(not _label(v) for v in resources) or len(set(resources)) != len(resources)):
            raise ValueError('Invalid candidate resources')
        row['resource_ids'] = frozenset(resources)
        for name in ('start', 'end'):
            if type(row[name]) is not str:
                raise ValueError('Invalid candidate time')
            row[name] = datetime.fromisoformat(row[name])
        candidates.append(ApprovedCandidateContent(**row))
    values['candidates'] = tuple(candidates)
    return ApprovedSchedulingContent(**values)
