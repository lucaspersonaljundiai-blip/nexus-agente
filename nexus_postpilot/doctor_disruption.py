"""Pure planning for physician delays/emergencies. No external side effects."""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

class Kind(str, Enum):
    DELAY = "delay"
    EMERGENCY = "emergency"

@dataclass(frozen=True)
class Appointment:
    appointment_id: str
    doctor_id: str
    start: datetime
    end: datetime

@dataclass(frozen=True)
class ProposedAction:
    appointment_id: str
    action: str
    reason: str

@dataclass(frozen=True)
class Plan:
    command_id: str
    doctor_id: str
    kind: Kind
    actions: tuple[ProposedAction, ...]
    approval_required: bool = True

def plan(command_id: str, doctor_id: str, kind: Kind, now: datetime,
         appointments: list[Appointment], delay_minutes: int = 0) -> Plan:
    """Produce a proposal; caller must authorize, revalidate, and persist idempotently.

    DELAY affects at most next two consultations; EMERGENCY proposes rescheduling
    all remaining appointments today, never silently cancels or sends messages.
    """
    if not command_id.strip() or not doctor_id.strip() or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("identifiers and timezone-aware now required")
    if kind not in (Kind.DELAY, Kind.EMERGENCY):
        raise ValueError("invalid kind")
    if delay_minutes < 0 or (kind == Kind.DELAY and delay_minutes == 0):
        raise ValueError("invalid delay")
    seen = set()
    selected = []
    for appt in appointments:
        if not appt.appointment_id or not appt.doctor_id or appt.start.tzinfo is None or appt.end.tzinfo is None or appt.start >= appt.end:
            raise ValueError("invalid appointment")
        if appt.appointment_id in seen:
            raise ValueError("duplicate appointment")
        seen.add(appt.appointment_id)
        if appt.doctor_id == doctor_id and appt.end > now and appt.start.astimezone(now.tzinfo).date() == now.date():
            selected.append(appt)
    selected.sort(key=lambda a: (a.start, a.appointment_id))
    if kind == Kind.DELAY:
        selected = selected[:2]
        action, reason = "notify_possible_delay", "Delay possibility; confirm timing with doctor"
    else:
        action, reason = "offer_reschedule", "Doctor unavailable; offer alternate slot before changing booking"
    return Plan(command_id, doctor_id, kind, tuple(ProposedAction(a.appointment_id, action, reason) for a in selected))
