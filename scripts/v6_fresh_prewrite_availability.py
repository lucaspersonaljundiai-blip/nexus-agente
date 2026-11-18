"""V6 test: a NEW scoped Google busy read before the final Calendar CREATE.

An offer's original availability snapshot is not sufficient at second click:
another appointment may occupy the same interval in the meantime. This
private dependency must perform a fresh independently authorized Google READ
for the exact already-approved NIA Slot before any Google CREATE; it never
produces slots, tokens, outbound messages, or patient details.
"""
from datetime import datetime, timedelta

from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_integrado.nexus_adaptacao.rules import Appointment, Slot
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from .v6_independent_booking import Request
from .v6_pg_offer_store import StoredOffer


class V6FinalSlotReadAuthority:
    def __init__(self, *, trusted_slot, calendar_id, clock,
                 read_busy_fresh, local_authority, additional_slots=()):
        if (type(trusted_slot) is not Slot
                or type(calendar_id) is not str or not calendar_id
                or calendar_id.lower() in (
                    "primary", "default", "personal", "principal")
                or trusted_slot.status != "available"
                or type(trusted_slot.source_version) is not str
                or not trusted_slot.source_version
                or not all(callable(x) for x in (
                    clock, read_busy_fresh, local_authority))):
            raise PermissionError("Current test slot and Google reader required")
        if (type(additional_slots) is not tuple or len(additional_slots)>7
                or any(type(slot) is not Slot or slot.status != 'available'
                       or (slot.professional_id,slot.unit_id,slot.service_id,slot.source_version) !=
                          (trusted_slot.professional_id,trusted_slot.unit_id,trusted_slot.service_id,trusted_slot.source_version)
                       for slot in additional_slots)):
            raise PermissionError('Different approved test slots required')
        self._slots = {slot.slot_id: slot for slot in (trusted_slot, *additional_slots)}
        if len(self._slots) != 1+len(additional_slots):
            raise PermissionError('Duplicate test slot')
        self._slot = trusted_slot
        self._calendar = calendar_id
        self._clock = clock
        self._read = read_busy_fresh
        self._authority = local_authority

    def __call__(self, req, snapshot, intent):
        """Exact slot, up-to-date provider occupancy and live local authority.

        The reader callback must use a reviewed scoped V6 capability: the
        existing READ-vault adapter, or the private V6 WRITE-vault GET-only
        adapter with fresh policy/binding checks. A patient payload cannot
        supply a token or select a calendar. No legacy vault is opened by the
        isolated WRITE-vault path.
        It is invoked on EVERY call, with no shared cached busy evidence.
        """
        if (type(req) is not Request
                or type(snapshot) is not StoredOffer
                or type(intent) is not WriteIntent):
            return False
        try:
            slot = self._slots.get(req.slot_id)
            if slot is None:
                return False
            before = self._clock()
            if (type(before) is not datetime or before.tzinfo is None
                    or before.utcoffset() is None
                    or slot.start <= before
                    or (snapshot.offer.run_id, snapshot.offer.clinic_id,
                        snapshot.selected_slot) != (
                        req.run_id, req.clinic_id, req.slot_id)
                    or slot.slot_id != req.slot_id
                    or (slot.professional_id, slot.unit_id,
                        slot.start, slot.end) != (
                        intent.professional_id, intent.unit_id,
                        intent.start, intent.end)
                    or (intent.clinic_id, intent.calendar_id,
                        intent.operation_id) != (
                        req.clinic_id, self._calendar, req.operation_ref)
                    or not any(
                        sid == req.slot_id and when == slot.start.isoformat()
                        for sid, when in snapshot.offer.options)
                    or self._authority(req, snapshot, slot, intent) is not True):
                return False

            evidence = self._read(
                self._calendar, slot.professional_id, slot.unit_id,
                slot.start, slot.end)
            after = self._clock()
            if (type(evidence) is not GoogleBusySnapshot
                    or type(after) is not datetime
                    or after.tzinfo is None or after.utcoffset() is None
                    or not before <= after < intent.start
                    or after - before > timedelta(seconds=30)
                    or (evidence.calendar_id, evidence.professional_id,
                        evidence.unit_id) != (
                        self._calendar, slot.professional_id, slot.unit_id)
                    or not evidence.covers(slot.start, slot.end)
                    or not before-timedelta(seconds=2) <=
                        evidence.fetched_at <= after):
                return False
            evidence.require_fresh(
                now=after, max_age=timedelta(seconds=30))
            for blocker in evidence.blockers:
                if (type(blocker) is not Appointment
                        or (blocker.professional_id, blocker.unit_id) != (
                            slot.professional_id, slot.unit_id)):
                    return False
                left = blocker.start - timedelta(
                    minutes=blocker.buffer_before_minutes)
                right = blocker.end + timedelta(
                    minutes=blocker.buffer_after_minutes)
                if slot.start < right and left < slot.end:
                    return False
            # Rules can be revoked while Google GET is in flight. Never
            # trust only the previously approved offer and first check.
            return self._authority(req, snapshot, slot, intent) is True
        except Exception:
            return False

