"""Teste de integração entre snapshot Google fictício e fluxo NEXUS offline."""
import unittest
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from nexus_adaptacao.google_readonly import fetch_google_busy_snapshot
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 10, 20, 8, tzinfo=TZ)


def event(idx, hour):
    return {"id": idx, "status": "confirmed", "transparency": "opaque",
            "start": {"dateTime":datetime(2026,10,22,hour,tzinfo=TZ).isoformat()},
            "end": {"dateTime":datetime(2026,10,22,hour+1,tzinfo=TZ).isoformat()}}


def snapshot(events):
    return fetch_google_busy_snapshot(
        calendar_id="test@invalid.example", professional_id="p", unit_id="u",
        period_start=NOW, period_end=datetime(2026,11,1,tzinfo=TZ),
        bearer_token="ficticio", fetched_at=NOW,
        page_loader=lambda _url, _headers: {"items": events},
    )


def scenario(blockers):
    service = ServiceProfile("consulta", "medicina", 60)
    prac = Practitioner("p", frozenset({"medicina"}))
    def slot(id, hour, day=22):
        start=datetime(2026,10,day,hour,tzinfo=TZ)
        return Slot(id,"consulta","p","u",start,start+timedelta(hours=1))
    return SimulatedAgenda([service], [prac],
            [slot("9h",9),slot("10h",10),slot("11h",11),slot("original",14,30)],
            [ClientPreference("paciente-ficticio", "consulta", True)],
            [Booking("reserva", "paciente-ficticio", "consulta", "original")],
            external_blockers=blockers)


class GoogleFlowTest(unittest.TestCase):
    def test_01_blocks_live_busy_and_releases_old_slot(self):
        snap=snapshot([event("a",9),event("b",10)])
        agenda=scenario(snap.blockers)
        self.assertEqual([s.slot_id for s in agenda.available_for("paciente-ficticio",now=NOW)], ["11h"])
        offer=agenda.create_offer("paciente-ficticio",now=NOW)
        res=agenda.respond(offer.offer_id,"11h",now=NOW)
        self.assertEqual(res.status,"confirmed")
        self.assertEqual(res.freed_slot_id,"original")
        self.assertEqual(agenda.active_count(),1)

    def test_02_recheck_new_busy_after_offer_disallows_action(self):
        agenda=scenario(snapshot([]).blockers)
        offer=agenda.create_offer("paciente-ficticio",now=NOW)
        agenda.replace_external_blockers(snapshot([event("third_party",11)]).blockers,now=NOW)
        result=agenda.respond(offer.offer_id,"11h",now=NOW)
        self.assertEqual(result.status,"rejected")
        self.assertEqual(result.reason,"vaga_indisponivel_ao_confirmar")
        self.assertEqual(agenda.bookings["reserva"].slot_id,"original")

    def test_03_duplicate_accept_idempotent(self):
        agenda=scenario(snapshot([]).blockers)
        offer=agenda.create_offer("paciente-ficticio",now=NOW)
        self.assertEqual(agenda.respond(offer.offer_id,"11h",now=NOW).status,"confirmed")
        self.assertEqual(agenda.respond(offer.offer_id,"11h",now=NOW).status,"already_confirmed")

    def test_04_transparent_event_does_not_block(self):
        ev=event("a",9)
        ev["transparency"]="transparent"
        snap=snapshot([ev])
        self.assertEqual(len(snap.blockers),0)
        agenda=scenario(snap.blockers)
        self.assertEqual(len(agenda.available_for("paciente-ficticio",now=NOW)),3)

    def test_05_only_test_calendar_for_source(self):
        snap=snapshot([])
        self.assertEqual(snap.calendar_id,"test@invalid.example")


if __name__ == "__main__":
    unittest.main()
