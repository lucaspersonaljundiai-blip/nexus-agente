"""Integração ponta-a-ponta da leitura Google (simulada), SEM REDE.

O Google Calendar conectado na conta do usuário NÃO é consultado por este script;
as respostas abaixo imitam o formato mínimo da API e usam pacientes fictícios.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from nexus_adaptacao.google_readonly import fetch_google_busy_snapshot
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 10, 20, 8, tzinfo=TZ)


def event(identifier, day, hour):
    return {
        "id": identifier, "status": "confirmed", "transparency": "opaque",
        "start": {"dateTime": datetime(2026, 10, day, hour, tzinfo=TZ).isoformat()},
        "end": {"dateTime": datetime(2026, 10, day, hour+1, tzinfo=TZ).isoformat()},
    }


def fake_google_get(url, headers):
    assert url.startswith("https://www.googleapis.com/calendar/v3/calendars/")
    assert "Authorization" in headers
    return {"items": [event("simulado-a", 22, 9),
                      event("simulado-b", 22, 10),
                      event("simulado-c", 29, 14)]}


snapshot = fetch_google_busy_snapshot(
    calendar_id="demo-google-nexus@invalid.test", professional_id="clinico",
    unit_id="clinica", period_start=NOW,
    period_end=datetime(2026, 11, 2, tzinfo=TZ),
    bearer_token="somente-ficticio", fetched_at=NOW,
    page_loader=fake_google_get,
)
service = ServiceProfile("consulta", "medicina", 60)
professional = Practitioner("clinico", frozenset({"medicina"}))


def slot(name, day, hour):
    return Slot(name, "consulta", "clinico", "clinica",
                datetime(2026,10,day,hour,tzinfo=TZ),
                datetime(2026,10,day,hour+1,tzinfo=TZ))


agenda = SimulatedAgenda(
    [service], [professional],
    [slot("22-9",22,9), slot("22-10",22,10),slot("22-11",22,11),
     slot("29-14",29,14),slot("30-14",30,14)],
    [ClientPreference("PESSOA-FICTICIA", "consulta", True)],
    [Booking("B-001", "PESSOA-FICTICIA", "consulta", "30-14")],
    external_blockers=snapshot.blockers,
)
choices = agenda.available_for("PESSOA-FICTICIA", now=NOW)
print("Bloqueios lidos da API fictícia:", len(snapshot.blockers))
print("Opções compatíveis:", [s.slot_id for s in choices])
offer = agenda.create_offer("PESSOA-FICTICIA", now=NOW)
print("Oferta:\n", agenda.offer_message(offer.offer_id))
decision = agenda.respond(offer.offer_id, "22-11", now=NOW)
print("Aceite:", decision.status, "| nova vaga liberada:", decision.freed_slot_id)
print("Modo: teste em memória. Nenhum evento do Google foi criado ou alterado.")
