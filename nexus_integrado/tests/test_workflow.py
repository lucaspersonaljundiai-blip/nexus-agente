"""Testes 100% fictícios do fluxo de resposta/antecipação em cascata."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 10, 20, 8, 0, tzinfo=TZ)
BASE = datetime(2026, 10, 22, 10, 0, tzinfo=TZ)


def fixture(*, specialty="medicina", extra_open=False, approval=False, nonconsenting=False):
    service = ServiceProfile("consulta", specialty, 30,
                             required_resources=frozenset({"sala_1"}),
                             requires_human_approval=approval)
    practitioner = Practitioner("profissional_1", frozenset({specialty}))
    slots = [
        Slot("hoje", "consulta", "profissional_1", "unidade_1", BASE,
             BASE + timedelta(minutes=30), frozenset({"sala_1"}), source_version="v1"),
        Slot("semana1", "consulta", "profissional_1", "unidade_1",
             BASE+timedelta(days=7), BASE+timedelta(days=7, minutes=30),
             frozenset({"sala_1"}), source_version="v1"),
        Slot("semana2", "consulta", "profissional_1", "unidade_1",
             BASE+timedelta(days=14), BASE+timedelta(days=14, minutes=30),
             frozenset({"sala_1"}), source_version="v1"),
    ]
    if extra_open:
        slots.append(Slot("alternativa", "consulta", "profissional_1", "unidade_1",
                          BASE+timedelta(hours=2), BASE+timedelta(hours=2, minutes=30),
                          frozenset({"sala_1"}), source_version="v1"))
    patients = [
        ClientPreference("A", "consulta", not nonconsenting),
        ClientPreference("B", "consulta", True),
        ClientPreference("novo", "consulta", True, waiting_for_new_appointment=True),
    ]
    bookings = [Booking("agA", "A", "consulta", "semana1"),
                Booking("agB", "B", "consulta", "semana2")]
    return SimulatedAgenda([service], [practitioner], slots, patients, bookings)


class WorkflowTests(unittest.TestCase):
    def test_01_repeated_response_idempotent(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        a = engine.respond(offer.offer_id, "hoje", now=NOW)
        b = engine.respond(offer.offer_id, "hoje", now=NOW)
        self.assertEqual(a.status, "confirmed")
        self.assertEqual(b.status, "already_confirmed")
        self.assertEqual(a.booking_id, b.booking_id)
        self.assertEqual(a.freed_slot_id, "semana1")
        self.assertEqual(engine.active_count(), 2)

    def test_02_cascade_ends_in_new_booking(self):
        engine = fixture()
        first = engine.next_offer_for_vacancy("hoje", now=NOW)
        self.assertEqual(first.patient_token, "A")
        self.assertEqual(engine.respond(first.offer_id, "hoje", now=NOW).freed_slot_id, "semana1")
        second = engine.next_offer_for_vacancy("semana1", now=NOW)
        self.assertEqual(second.patient_token, "B")
        self.assertEqual(engine.respond(second.offer_id, "semana1", now=NOW).freed_slot_id, "semana2")
        third = engine.next_offer_for_vacancy("semana2", now=NOW)
        self.assertEqual(third.patient_token, "novo")
        result = engine.respond(third.offer_id, "semana2", now=NOW)
        self.assertEqual(result.status, "confirmed")
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(engine.active_count(), 3)
        self.assertEqual(engine.bookings["agA"].slot_id, "hoje")
        self.assertEqual(engine.bookings["agB"].slot_id, "semana1")
        self.assertEqual(engine.bookings[result.booking_id].slot_id, "semana2")
        self.assertEqual(len([x for x in engine.audit if x.event == "vaga_liberada_por_antecipacao"]), 2)

    def test_03_all_compatible_choices_in_one_message(self):
        engine = fixture(extra_open=True)
        offer = engine.create_offer("A", now=NOW)
        self.assertEqual(set(offer.option_ids), {"hoje", "alternativa"})
        text = engine.offer_message(offer.offer_id)
        self.assertIn("1. 22/10 às 10:00", text)
        self.assertIn("2. 22/10 às 12:00", text)
        self.assertIn("Sujeito à confirmação", text)

    def test_04_cannot_accept_option_not_offered(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        self.assertEqual(engine.respond(offer.offer_id, "semana2", now=NOW).reason, "opcao_nao_oferecida")
        self.assertEqual(engine.bookings["agA"].slot_id, "semana1")
        self.assertEqual(offer.status, "pending")

    def test_05_expired_offer_rejected(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW, ttl_minutes=1)
        response = engine.respond(offer.offer_id, "hoje", now=NOW+timedelta(minutes=1))
        self.assertEqual(response.reason, "oferta_expirada")
        self.assertEqual(engine.bookings["agA"].slot_id, "semana1")

    def test_06_refusal_does_not_change_bookings(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        self.assertEqual(engine.respond(offer.offer_id, None, now=NOW).status, "declined")
        self.assertEqual(engine.active_count(), 2)
        self.assertEqual(engine.bookings["agA"].slot_id, "semana1")

    def test_07_cancel_pending_keeps_slot_occupied(self):
        engine = fixture()
        engine.mark_cancel_pending("agA", now=NOW)
        self.assertNotIn("semana1", [s.slot_id for s in engine.available_for("B", now=NOW)])
        self.assertNotIn("semana1", [s.slot_id for s in engine.available_for("novo", now=NOW)])
        self.assertEqual(engine.active_count(), 2)

    def test_08_confirmed_cancellation_releases_slot(self):
        engine = fixture()
        engine.mark_cancel_pending("agA", now=NOW)
        self.assertEqual(engine.confirm_cancel("agA", now=NOW), "semana1")
        self.assertIn("semana1", [s.slot_id for s in engine.available_for("B", now=NOW)])
        self.assertEqual(engine.active_count(), 1)

    def test_09_confirm_cancel_is_idempotent(self):
        engine = fixture()
        self.assertEqual(engine.confirm_cancel("agA", now=NOW), "semana1")
        self.assertEqual(engine.confirm_cancel("agA", now=NOW), "semana1")
        self.assertEqual(engine.active_count(), 1)

    def test_10_no_consent_no_offer(self):
        engine = fixture(nonconsenting=True)
        self.assertIsNone(engine.create_offer("A", now=NOW))
        self.assertEqual(engine.next_offer_for_vacancy("hoje", now=NOW).patient_token, "B")

    def test_11_human_approval_prohibits_automatic_offer(self):
        engine = fixture(approval=True)
        self.assertIsNone(engine.create_offer("A", now=NOW))
        self.assertIsNone(engine.next_offer_for_vacancy("hoje", now=NOW))

    def test_12_revalidation_rejects_changed_source_snapshot(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        engine.replace_slot_snapshot(replace(engine.slots["hoje"], source_version="v2"), now=NOW)
        self.assertEqual(engine.respond(offer.offer_id, "hoje", now=NOW).reason,
                         "vaga_alterada_desde_oferta")

    def test_13_competing_offers_first_confirmation_wins(self):
        engine = fixture()
        a = engine.create_offer("A", now=NOW)
        b = engine.create_offer("B", now=NOW)
        self.assertIn("hoje", a.option_ids)
        self.assertIn("hoje", b.option_ids)
        self.assertEqual(engine.respond(a.offer_id, "hoje", now=NOW).status, "confirmed")
        self.assertEqual(engine.respond(b.offer_id, "hoje", now=NOW).reason,
                         "vaga_indisponivel_ao_confirmar")
        self.assertEqual(engine.active_count(), 2)

    def test_14_multi_thread_contention_only_one_wins(self):
        engine = fixture()
        a = engine.create_offer("A", now=NOW)
        b = engine.create_offer("B", now=NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda o: engine.respond(o.offer_id, "hoje", now=NOW), (a,b)))
        self.assertEqual(sum(x.status == "confirmed" for x in results), 1)
        self.assertEqual(sum(x.status == "rejected" for x in results), 1)
        self.assertEqual(engine.active_count(), 2)

    def test_15_no_unrequested_contact_to_nonwaitlisted(self):
        engine = fixture()
        engine.patients["novo"] = replace(engine.patients["novo"],
                                         waiting_for_new_appointment=False)
        self.assertIsNone(engine.create_offer("novo", now=NOW))

    def test_16_previous_slot_is_not_offered_for_postponement(self):
        engine = fixture()
        opts = engine.available_for("B", now=NOW)
        self.assertNotIn("semana2", [x.slot_id for x in opts])
        self.assertIn("hoje", [x.slot_id for x in opts])

    def test_17_no_duplicate_active_offer(self):
        engine = fixture()
        first = engine.create_offer("A", now=NOW)
        again = engine.create_offer("A", now=NOW)
        self.assertIs(first, again)
        self.assertEqual(len(engine.offers), 1)

    def test_18_new_offer_after_expiry(self):
        engine = fixture()
        first = engine.create_offer("A", now=NOW, ttl_minutes=1)
        again = engine.create_offer("A", now=NOW+timedelta(minutes=2))
        self.assertNotEqual(first.offer_id, again.offer_id)
        self.assertEqual(first.status, "expired")

    def test_19_cannot_select_after_decline(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        engine.respond(offer.offer_id, None, now=NOW)
        self.assertEqual(engine.respond(offer.offer_id, "hoje", now=NOW).reason,
                         "oferta_declined")

    def test_20_cancel_original_after_offer_blocks_move(self):
        engine = fixture()
        offer = engine.create_offer("A", now=NOW)
        engine.confirm_cancel("agA", now=NOW)
        result = engine.respond(offer.offer_id, "hoje", now=NOW)
        self.assertEqual(result.reason, "agendamento_original_alterado")
        self.assertEqual(engine.active_count(), 1)

    def test_21_invalid_ttl(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.create_offer("A", now=NOW, ttl_minutes=0)

    def test_22_naive_now_disallowed(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.create_offer("A", now=NOW.replace(tzinfo=None))

    def test_23_unknown_slot_not_created(self):
        engine = fixture()
        with self.assertRaises(KeyError):
            engine.next_offer_for_vacancy("inventado", now=NOW)

    def test_24_cannot_overwrite_service_type_in_snapshot(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.replace_slot_snapshot(replace(engine.slots["hoje"],service_id="outro"),now=NOW)

    def test_25_exclude_patient_not_interested_in_date(self):
        engine = fixture()
        engine.patients["A"] = replace(engine.patients["A"],
                                       not_before=BASE+timedelta(days=1))
        self.assertIsNone(engine.create_offer("A", now=NOW))

    def test_26_unit_preference_enforced(self):
        engine = fixture()
        engine.patients["A"] = replace(engine.patients["A"],
                                       allowed_unit_ids=frozenset({"outra_unidade"}))
        self.assertIsNone(engine.create_offer("A", now=NOW))

    def test_27_next_candidate_after_refusal(self):
        engine = fixture()
        first = engine.next_offer_for_vacancy("hoje", now=NOW)
        self.assertEqual(first.patient_token, "A")
        engine.respond(first.offer_id, None, now=NOW)
        next_offer = engine.next_offer_for_vacancy("hoje", now=NOW)
        self.assertEqual(next_offer.patient_token, "B")
        self.assertNotEqual(first.offer_id, next_offer.offer_id)

    def test_28_candidate_not_offered_same_vacancy_twice(self):
        engine = fixture()
        first = engine.next_offer_for_vacancy("hoje", now=NOW)
        engine.respond(first.offer_id, None, now=NOW)
        second = engine.next_offer_for_vacancy("hoje", now=NOW)
        engine.respond(second.offer_id, None, now=NOW)
        third = engine.next_offer_for_vacancy("hoje", now=NOW)
        self.assertEqual(third.patient_token, "novo")
        engine.respond(third.offer_id, None, now=NOW)
        self.assertIsNone(engine.next_offer_for_vacancy("hoje", now=NOW))

    def test_29_new_booking_not_repeated_after_confirmed(self):
        engine = fixture()
        offer = engine.create_offer("novo", now=NOW)
        first = engine.respond(offer.offer_id, "hoje", now=NOW)
        self.assertEqual(first.status, "confirmed")
        self.assertEqual(engine.respond(offer.offer_id, "hoje", now=NOW).status, "already_confirmed")
        self.assertIsNone(engine.create_offer("novo", now=NOW))
        self.assertEqual(engine.active_count(), 3)

    def test_30_cancelled_booking_is_not_active(self):
        engine = fixture()
        engine.confirm_cancel("agA", now=NOW)
        self.assertIsNone(engine.create_offer("A", now=NOW))

    def test_31_rejected_mismatched_service(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.__class__(engine.services.values(), engine.practitioners.values(),
                             engine.slots.values(),engine.patients.values(),
                             [Booking("x", "A", "outro", "semana1")])

    def test_32_reject_duplicate_booking_patient(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.__class__(engine.services.values(), engine.practitioners.values(),
                             engine.slots.values(),engine.patients.values(),
                             [Booking("x", "A", "consulta", "semana1"),
                              Booking("y", "A", "consulta", "semana2")])

    def test_33_reject_two_bookings_in_same_slot(self):
        engine = fixture()
        with self.assertRaises(ValueError):
            engine.__class__(engine.services.values(), engine.practitioners.values(),
                             engine.slots.values(),engine.patients.values(),
                             [Booking("x", "A", "consulta", "semana1"),
                              Booking("y", "B", "consulta", "semana1")])

    def test_34_reject_missing_professional_reference(self):
        engine = fixture()
        bad_slots = [replace(x,professional_id="inexistente") if x.slot_id=="hoje" else x
                     for x in engine.slots.values()]
        with self.assertRaises(ValueError):
            engine.__class__(engine.services.values(), engine.practitioners.values(),
                             bad_slots, engine.patients.values(), engine.bookings.values())

    def test_35_refuse_stale_taken_slot_for_new_patient(self):
        engine = fixture()
        new = engine.create_offer("novo",now=NOW)
        a = engine.create_offer("A",now=NOW)
        self.assertEqual(engine.respond(a.offer_id,"hoje",now=NOW).status,"confirmed")
        self.assertEqual(engine.respond(new.offer_id,"hoje",now=NOW).status,"rejected")
        self.assertEqual(engine.active_count(),2)

    def test_36_offline_supports_fisioterapia(self):
        engine = fixture(specialty="fisioterapia")
        offer = engine.create_offer("A",now=NOW)
        self.assertEqual(engine.respond(offer.offer_id,"hoje",now=NOW).status,"confirmed")

    def test_37_offline_supports_psicologia(self):
        engine = fixture(specialty="psicologia")
        offer = engine.create_offer("A",now=NOW)
        self.assertEqual(engine.respond(offer.offer_id,"hoje",now=NOW).status,"confirmed")

    def test_38_offline_supports_odontologia(self):
        engine = fixture(specialty="odontologia")
        offer = engine.create_offer("A",now=NOW)
        self.assertEqual(engine.respond(offer.offer_id,"hoje",now=NOW).status,"confirmed")

    def test_39_confirm_explicit_selection_other_option(self):
        engine = fixture(extra_open=True)
        offer = engine.create_offer("A",now=NOW)
        self.assertEqual(engine.respond(offer.offer_id,"alternativa",now=NOW).selected_slot_id,"alternativa")
        self.assertEqual(engine.bookings["agA"].slot_id,"alternativa")

    def test_40_disallow_confirm_if_time_passed(self):
        engine = fixture()
        offer = engine.create_offer("A",now=NOW,ttl_minutes=100000)
        self.assertEqual(engine.respond(offer.offer_id,"hoje",now=BASE+timedelta(minutes=1)).reason,
                         "vaga_indisponivel_ao_confirmar")


if __name__ == "__main__":
    unittest.main()
