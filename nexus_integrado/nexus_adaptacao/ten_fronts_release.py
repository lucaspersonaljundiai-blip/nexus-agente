"""Auditable 10-track planning dashboard; does not deploy or certify readiness."""
from __future__ import annotations
from dataclasses import dataclass

TRACKS = {
    "scheduling": "motor de agendamento e cascata",
    "integrations": "Meta WhatsApp e Google Calendar",
    "security": "proteção de dados, autorizações e recuperação",
    "billing": "precificação por clínica e pacientes atendidos",
    "acquisition": "captação de clínicas sem contato não autorizado",
    "conversation": "enquetes, contexto e confirmação em dois cliques",
    "dashboard": "indicadores de agenda sem dados clínicos",
    "tests": "teste automatizado, regressão e simulação",
    "commercial": "validação de proposta e disposição a pagar",
    "scalability": "operação multi-clínica e observabilidade",
}


@dataclass(frozen=True)
class TrackEvidence:
    track: str
    state: str
    artifact: str

    def __post_init__(self):
        if self.track not in TRACKS:
            raise ValueError("Frente desconhecida")
        if self.state not in ("tested_offline", "design_only", "external_blocked"):
            raise ValueError("Estado desconhecido")
        if not isinstance(self.artifact, str) or not 6 <= len(self.artifact) <= 200:
            raise ValueError("Evidência desconhecida")


def report_tracks(evidence: tuple[TrackEvidence, ...]) -> dict:
    if not isinstance(evidence, tuple) or any(not isinstance(e, TrackEvidence) for e in evidence):
        raise ValueError("Matriz inválida")
    if len({e.track for e in evidence}) != len(evidence):
        raise ValueError("Evidências repetidas")
    indexed = {e.track: e for e in evidence}
    rows = [{"key": track, "name": name,
             "state": indexed[track].state if track in indexed else "unverified",
             "artifact": indexed[track].artifact if track in indexed else None}
            for track, name in TRACKS.items()]
    return {"tracks": rows, "reported": len(evidence), "total": len(TRACKS),
            "deployment_approved": False, "production_integrations_verified": False,
            "evidence_is_self_reported": True}
