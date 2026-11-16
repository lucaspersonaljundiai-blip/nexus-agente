"""V6 guarded offer approval from configured NIA slots and recent busy data.

A Google empty/busy response does NOT create a slot. The trusted host must
supply explicit Slot entries from its existing appointment rules and a fresh
scoped GoogleBusySnapshot, together with a current LOCAL resource/consent
authority. This function does NO provider I/O and is safe to recheck while
the offer row is held under its short PostgreSQL lock.
"""
from datetime import datetime, timedelta
from dataclasses import dataclass

from nexus_integrado.nexus_adaptacao.rules import Slot, Appointment
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot
from .v6_reused_menus import V6Offer


@dataclass(frozen=True)
class V6ScopedOfferApproval:
    run_id: str
    clinic_id: str
    calendar_id: str
    professional_id: str
    unit_id: str
    configured_slots: tuple[Slot, ...]
    busy: GoogleBusySnapshot
    clock: object
    local_authority: object

    def __call__(self, offer):
        try:
            now = self.clock()
            if (type(offer) is not V6Offer
                    or type(self.configured_slots) is not tuple
                    or not self.configured_slots
                    or type(self.busy) is not GoogleBusySnapshot
                    or type(now) is not datetime
                    or now.tzinfo is None or now.utcoffset() is None
                    or not callable(self.local_authority)
                    or (offer.run_id, offer.clinic_id) != (
                        self.run_id, self.clinic_id)
                    or not now < offer.expires_at <= now + timedelta(minutes=10)
                    or (self.busy.calendar_id, self.busy.professional_id,
                        self.busy.unit_id) != (
                        self.calendar_id, self.professional_id, self.unit_id)):
                return False
            self.busy.require_fresh(
                now=now, max_age=timedelta(minutes=2))
            slots = {}
            for slot in self.configured_slots:
                if (type(slot) is not Slot or slot.slot_id in slots
                        or (slot.professional_id, slot.unit_id) != (
                            self.professional_id, self.unit_id)
                        or slot.status != "available"
                        or type(slot.source_version) is not str
                        or not slot.source_version
                        or slot.start <= now
                        or not self.busy.covers(slot.start, slot.end)):
                    return False
                slots[slot.slot_id] = slot
            if (not 1 <= len(offer.options) <= 8
                    or len({slot for slot, _ in offer.options}) !=
                    len(offer.options)):
                return False
            for slot_id, iso_time in offer.options:
                slot = slots.get(slot_id)
                if (slot is None or type(iso_time) is not str
                        or slot.start.isoformat() != iso_time
                        or self.local_authority(offer, slot) is not True):
                    return False
                for blocker in self.busy.blockers:
                    if (type(blocker) is not Appointment
                            or (blocker.professional_id, blocker.unit_id) !=
                                (self.professional_id, self.unit_id)):
                        return False
                    busy_start = (blocker.start - timedelta(
                        minutes=blocker.buffer_before_minutes))
                    busy_end = (blocker.end + timedelta(
                        minutes=blocker.buffer_after_minutes))
                    if slot.start < busy_end and busy_start < slot.end:
                        return False
            return True
        except Exception:
            # Missing rule version, malformed availability, deleted operator
            # consent or unknown resource effect cannot create an offer.
            return False
