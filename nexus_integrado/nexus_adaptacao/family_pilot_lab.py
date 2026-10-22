"""Clínica fictícia para piloto familiar com quatro pacientes e um médico.

Extensão OFFLINE de TwoTesterBookingLab; não acessa ou envia mensagens do
WhatsApp, não armazena telefones reais e não escreve na agenda Google.
Apenas o token simbólico do médico obtém a visão com briefings simulados.
"""
from __future__ import annotations

from .two_tester_booking_lab import TwoTesterBookingLab, MockSlot

FAMILY_TESTERS = (
    "mock.tester.pai",
    "mock.tester.esposa",
    "mock.tester.mae",
    "mock.tester.irma",
)
DOCTOR = "mock.doctor.clinica"
FICTITIOUS_SLOTS = (
    MockSlot("mock.slot.seg0900", "SEG 09:00 - FICTICIO"),
    MockSlot("mock.slot.seg1030", "SEG 10:30 - FICTICIO"),
    MockSlot("mock.slot.ter0900", "TER 09:00 - FICTICIO"),
    MockSlot("mock.slot.ter1030", "TER 10:30 - FICTICIO"),
    MockSlot("mock.slot.qua1400", "QUA 14:00 - FICTICIO"),
)


class FamilyClinicPilot(TwoTesterBookingLab):
    """Estado compartilhado por quatro participantes; médico só consulta."""

    def __init__(self):
        super().__init__(testers=FAMILY_TESTERS, slots=FICTITIOUS_SLOTS)

    def doctor_view(self, *, actor: str) -> dict:
        if not isinstance(actor, str) or actor != DOCTOR:
            raise PermissionError("Acesso reservado ao médico fictício")
        with self._lock:
            rows = []
            for slot in self._slots:
                patient = self._reservations.get(slot.slot_id)
                session = self._sessions.get(patient) if patient else None
                briefing = session.briefing if session else None
                rows.append({
                    "horario": slot.label,
                    "status": "reservado" if patient else "livre",
                    "participante": (patient.removeprefix("mock.tester.")
                                     if patient else None),
                    "briefing": (
                        {
                            "motivo_consulta": briefing["motivo_consulta"],
                            "tipo_consulta": briefing["tipo_consulta"],
                            "possui_exames": briefing["possui_exames"],
                            "quais_exames": list(briefing["quais_exames"]),
                        } if briefing else None
                    ),
                })
            return {
                "demo_only": True,
                "read_only": True,
                "role": "doctor",
                "agenda": rows,
                "confirmed": len(self._reservations),
                "available": len(self._slots) - len(self._reservations),
                "patient_names_fictitious": True,
                "outbound_messages": 0,
                "external_calendar_writes": 0,
            }

    def doctor_command(self, *, actor: str, message: str) -> dict:
        if not isinstance(message, str):
            raise TypeError("Comando inválido")
        if message.strip().casefold() not in ("agenda", "resumo"):
            raise ValueError("Comando permitido: AGENDA ou RESUMO")
        return self.doctor_view(actor=actor)
