"""Rodada pronta de simulação local com dois participantes e horários fictícios.

Executar: cd nexus_integrado && python -m nexus_adaptacao.two_tester_booking_demo
Não envia mensagens ou escreve na agenda Google/WhatsApp.
"""
from __future__ import annotations

import json

from .two_tester_booking_lab import TwoTesterBookingLab, MockSlot


def simulate() -> dict:
    clinic = TwoTesterBookingLab(
        testers=("mock.tester.a", "mock.tester.b"),
        slots=(MockSlot("mock.slot.um", "TER 09:00 — FICTÍCIO"),
               MockSlot("mock.slot.dois", "TER 14:00 — FICTÍCIO")),
    )
    events = []
    for name, label in (("mock.tester.a", "A"),
                        ("mock.tester.b", "B")):
        events.append({"tester": label, "status": clinic.begin(name).status})
        for i, text in enumerate(("avaliacao ficticia", "1", "2"), 1):
            result = clinic.receive(tester=name,
                message_id=f"mock.message.{label.lower()}-{i}", message=text)
            events.append({"tester": label, "status": result.status})
        choice = clinic.receive(tester=name,
            message_id=f"mock.message.{label.lower()}-4", message="1")
        events.append({"tester": label, "status": choice.status})
    first = clinic.receive(tester="mock.tester.a",
                           message_id="mock.message.a-5", message="CONFIRMAR")
    second = clinic.receive(tester="mock.tester.b",
                            message_id="mock.message.b-5", message="CONFIRMAR")
    events.append({"tester": "A", "status": first.status})
    events.append({"tester": "B", "status": second.status})
    alternate = clinic.receive(tester="mock.tester.b",
                               message_id="mock.message.b-6", message="1")
    events.append({"tester": "B", "status": alternate.status})
    completed = clinic.receive(tester="mock.tester.b",
                               message_id="mock.message.b-7", message="CONFIRMAR")
    events.append({"tester": "B", "status": completed.status})
    summary = clinic.summary()
    if (summary["confirmed_testers"] != 2 or
            summary["fictional_slots_booked"] != 2 or
            not summary["no_double_bookings"]):
        raise AssertionError("Conflito de agenda não resolvido")
    return {"story": events, "summary": summary}


def main() -> int:
    print(json.dumps(simulate(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
