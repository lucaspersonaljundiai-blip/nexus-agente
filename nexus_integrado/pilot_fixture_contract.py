"""Fail-closed contract for the four-patient, offline NEXUS pilot fixture.

Checks the claimed *scenario configuration*, not participant identities,
authentic consent, a provider receipt, or operational readiness.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


EXPECTED_POLICY = {
    'max_automatic_moves_per_booking': 1,
    'max_automatic_moves_per_chain': 2,
    'prefer_eligible_waitlist': True,
    'single_slot_per_automatic_offer': True,
    'offer_ttl_minutes': 20,
}
EXPECTED_PATIENT_SLOTS = {
    'ana': 'H1', 'bruno': 'H2', 'carla': 'H3', 'diego': None,
}


def validate_pilot_fixture(fixture: dict) -> None:
    """Refuse a modified fixture that would make the fixed demo misleading.

    The runner has hard-coded cascade settings and final assertions. Its JSON
    report must not claim fixture policy/synthetic status it never enforced.
    """
    if not isinstance(fixture, dict) or type(fixture.get('schema_version')) is not int \
            or fixture['schema_version'] != 1 or fixture.get('synthetic_only') is not True:
        raise ValueError('Pilot fixture must be schema v1 and synthetic-only')
    if fixture.get('policy') != EXPECTED_POLICY:
        raise ValueError('Fixture policy differs from configured pilot behavior')
    for field in ('clinic_id', 'professional_id', 'unit_id'):
        if not isinstance(fixture.get(field), str) or not fixture[field]:
            raise ValueError(f'Missing fictitious {field}')
    service = fixture.get('service')
    if not isinstance(service, dict) or service.get('duration_minutes') != 30 \
            or any(not isinstance(service.get(k), str) or not service[k]
                   for k in ('id', 'specialty')):
        raise ValueError('Pilot requires one 30-minute service')
    try:
        zone = ZoneInfo(fixture['timezone'])
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError('Invalid fixture timezone') from exc

    def parse_local(value: str) -> datetime:
        try:
            dt = datetime.fromisoformat(value)
        except (ValueError, TypeError) as exc:
            raise ValueError('Invalid fixture date-time') from exc
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError('Fixture timestamps must have an explicit offset')
        if dt.utcoffset() != dt.astimezone(zone).utcoffset():
            raise ValueError('Fixture UTC offset disagrees with clinic timezone')
        return dt

    now = parse_local(fixture.get('now'))
    slots = fixture.get('slots')
    if not isinstance(slots, list) or len(slots) != 3 or \
            {s.get('id') for s in slots if isinstance(s, dict)} != {'H1', 'H2', 'H3'}:
        raise ValueError('Pilot requires exactly three distinct H1/H2/H3 slots')
    intervals = {}
    for slot in slots:
        start, end = parse_local(slot.get('start')), parse_local(slot.get('end'))
        if start <= now or end - start != timedelta(minutes=30):
            raise ValueError('Pilot slot must be future and exactly 30 minutes')
        intervals[slot['id']] = (start, end)
    if not (intervals['H1'][1] <= intervals['H2'][0] and
            intervals['H2'][1] <= intervals['H3'][0]):
        raise ValueError('Pilot slots must be chronologically ordered and disjoint')
    patients = fixture.get('patients')
    if not isinstance(patients, list) or len(patients) != 4:
        raise ValueError('Pilot must contain exactly four fictitious patient roles')
    patient_by_token = {p.get('token'): p for p in patients if isinstance(p, dict)}
    if set(patient_by_token) != set(EXPECTED_PATIENT_SLOTS):
        raise ValueError('Missing or duplicate synthetic patient role')
    for token, expected_slot in EXPECTED_PATIENT_SLOTS.items():
        patient = patient_by_token[token]
        if patient.get('initial_slot') != expected_slot:
            raise ValueError('Unexpected initial synthetic booking')
        first, last = patient.get('first_acceptable_slot'), patient.get('last_acceptable_slot')
        if first not in intervals or last not in intervals:
            raise ValueError('Unknown acceptable slot')
        if intervals[first][0] > intervals[last][0]:
            raise ValueError('Inverted patient availability')
        if expected_slot is not None and not (intervals[first][0] <=
                                              intervals[expected_slot][0] <= intervals[last][0]):
            raise ValueError('Initial booking outside patient availability')

