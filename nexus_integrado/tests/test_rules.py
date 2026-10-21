import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from nexus_adaptacao import (
    Appointment, OfferRequest, Practitioner, ServiceProfile, Slot,
    available_options, evaluate_slot, format_options_message,
)

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 10, 20, 9, 0, tzinfo=TZ)
START = datetime(2026, 10, 21, 10, 0, tzinfo=TZ)


class ScheduleRulesTest(unittest.TestCase):
    def setUp(self):
        self.service = ServiceProfile("retorno", "fisioterapia", 45, frozenset({"sala_a"}))
        self.professional = Practitioner("pro_1", frozenset({"fisioterapia"}))
        self.slot = Slot("vaga_1", "retorno", "pro_1", "unidade_1", START, START + timedelta(minutes=60), frozenset({"sala_a"}))
        self.request = OfferRequest("retorno", "pac_ficticio_1", True)

    def check(self, req=None, service=None, pro=None, slot=None, appts=(), now=NOW):
        return evaluate_slot(req or self.request, service or self.service,
                             pro or self.professional, slot or self.slot, appts, now=now)

    def make_appointment(self, **changes):
        obj = Appointment("a1", "pac_ficticio_2", "pro_1", "unidade_1", START,
                          START + timedelta(minutes=30), frozenset({"sala_a"}))
        return replace(obj, **changes)

    def test_01_available(self): self.assertTrue(self.check().permitted)
    def test_02_no_consent(self): self.assertEqual(self.check(req=replace(self.request, contact_authorized=False)).reason, "contato_nao_autorizado")
    def test_03_wrong_service_request(self): self.assertFalse(self.check(req=replace(self.request, service_id="consulta")).permitted)
    def test_04_wrong_service_slot(self): self.assertFalse(self.check(slot=replace(self.slot, service_id="consulta")).permitted)
    def test_05_inactive_professional(self): self.assertFalse(self.check(pro=replace(self.professional, active=False)).permitted)
    def test_06_wrong_professional(self): self.assertFalse(self.check(slot=replace(self.slot, professional_id="pro_2")).permitted)
    def test_07_wrong_specialty(self): self.assertFalse(self.check(pro=replace(self.professional, specialties=frozenset({"psicologia"}))).permitted)
    def test_08_permitted_services(self): self.assertFalse(self.check(pro=replace(self.professional, permitted_service_ids=frozenset({"triagem"}))).permitted)
    def test_09_patient_professional_choice(self): self.assertFalse(self.check(req=replace(self.request, allowed_professional_ids=frozenset({"pro_3"}))).permitted)
    def test_10_patient_unit_choice(self): self.assertFalse(self.check(req=replace(self.request, allowed_unit_ids=frozenset({"outro"}))).permitted)
    def test_11_reserved(self): self.assertFalse(self.check(slot=replace(self.slot, status="held")).permitted)
    def test_12_minimum_notice(self): self.assertFalse(self.check(service=replace(self.service, minimum_notice_minutes=2000)).permitted)
    def test_13_first_visit(self): self.assertFalse(self.check(req=replace(self.request, first_visit=True), service=replace(self.service, first_visit_allowed=False)).permitted)
    def test_14_resource_missing(self): self.assertFalse(self.check(slot=replace(self.slot, resource_ids=frozenset())).permitted)
    def test_15_too_short(self): self.assertFalse(self.check(slot=replace(self.slot, end=START + timedelta(minutes=30))).permitted)
    def test_16_outside_start(self): self.assertFalse(self.check(req=replace(self.request, not_before=START + timedelta(minutes=5))).permitted)
    def test_17_outside_end(self): self.assertFalse(self.check(req=replace(self.request, not_after=START + timedelta(minutes=20))).permitted)
    def test_18_professional_busy(self): self.assertEqual(self.check(appts=[self.make_appointment()]).reason, "conflito_profissional")
    def test_19_same_patient_other_professional(self): self.assertEqual(self.check(appts=[self.make_appointment(patient_token="pac_ficticio_1", professional_id="pro_99", resource_ids=frozenset())]).reason, "paciente_tem_outro_atendimento")
    def test_20_shared_room_busy(self): self.assertEqual(self.check(appts=[self.make_appointment(professional_id="pro_99")]).reason, "conflito_recurso")
    def test_21_different_room_other_professional(self): self.assertTrue(self.check(appts=[self.make_appointment(professional_id="pro_99", resource_ids=frozenset({"sala_b"}))]).permitted)
    def test_22_different_unit_resource_id(self): self.assertTrue(self.check(appts=[self.make_appointment(professional_id="pro_99", unit_id="unidade_2")]).permitted)
    def test_23_cancelled(self): self.assertTrue(self.check(appts=[self.make_appointment(status="cancelled")]).permitted)
    def test_24_pending_cancellation_busy(self): self.assertFalse(self.check(appts=[self.make_appointment(status="pending_cancel")]).permitted)
    def test_25_approval_required(self):
        r = self.check(service=replace(self.service, requires_human_approval=True))
        self.assertFalse(r.permitted)
        self.assertTrue(r.requires_human_approval)
    def test_26_buffer_collision(self):
        a = self.make_appointment(start=START - timedelta(minutes=50), end=START - timedelta(minutes=5))
        self.assertFalse(self.check(service=replace(self.service, buffer_before_minutes=10), appts=[a]).permitted)
    def test_27_back_to_back(self):
        a = self.make_appointment(start=START + timedelta(minutes=45), end=START + timedelta(minutes=75))
        self.assertTrue(self.check(appts=[a]).permitted)
    def test_28_existing_buffer(self):
        a = self.make_appointment(start=START + timedelta(minutes=47), end=START + timedelta(minutes=80), buffer_before_minutes=5)
        self.assertFalse(self.check(appts=[a]).permitted)
    def test_29_invalid_duration(self):
        with self.assertRaises(ValueError): replace(self.service, duration_minutes=0)
    def test_30_invalid_negative_buffer(self):
        with self.assertRaises(ValueError): replace(self.service, buffer_after_minutes=-1)
    def test_31_naive_dates_rejected(self):
        with self.assertRaises(ValueError): replace(self.slot, start=START.replace(tzinfo=None))
    def test_32_invalid_slot_window(self):
        with self.assertRaises(ValueError): replace(self.slot, end=START)
    def test_33_invalid_request_window(self):
        with self.assertRaises(ValueError): replace(self.request, not_before=START, not_after=START-timedelta(minutes=1))
    def test_34_all_valid_options_sorted(self):
        late = replace(self.slot, slot_id="late", start=START+timedelta(hours=2), end=START+timedelta(hours=3))
        result = available_options(self.request, self.service, {"pro_1": self.professional}, [late, self.slot], [], now=NOW)
        self.assertEqual([v.slot_id for v in result], ["vaga_1", "late"])
    def test_35_no_duplicate_same_time(self):
        other = replace(self.slot, slot_id="other")
        result = available_options(self.request, self.service, {"pro_1": self.professional}, [self.slot, other], [], now=NOW)
        self.assertEqual(len(result), 1)
    def test_36_no_unknown_professional(self):
        self.assertEqual(available_options(self.request, self.service, {}, [self.slot], [], now=NOW), [])
    def test_37_all_options_in_message(self):
        later = replace(self.slot, slot_id="2", start=START+timedelta(hours=1), end=START+timedelta(hours=2))
        msg = format_options_message([self.slot, later])
        self.assertIn("1. 21/10 às 10:00", msg)
        self.assertIn("2. 21/10 às 11:00", msg)
        self.assertIn("Sujeito à confirmação", msg)
    def test_38_no_options_message(self): self.assertIn("não encontramos", format_options_message([]))
    def test_39_naive_now_rejected(self):
        with self.assertRaises(ValueError): self.check(now=NOW.replace(tzinfo=None))
    def test_40_timezone_aware_utc(self):
        self.assertTrue(self.check(now=NOW.astimezone(timezone.utc)).permitted)
    def test_41_many_options_not_limited(self):
        slots = [replace(self.slot, slot_id=str(i), start=START+timedelta(hours=i), end=START+timedelta(hours=i, minutes=60)) for i in range(30)]
        self.assertEqual(len(available_options(self.request,self.service,{"pro_1":self.professional}, slots, (), now=NOW)), 30)
    def test_42_zero_notice_at_now(self):
        s = replace(self.slot, start=NOW, end=NOW+timedelta(minutes=60))
        self.assertTrue(self.check(slot=s).permitted)
    def test_48_buffer_after_must_fit_available_window(self):
        self.assertFalse(self.check(service=replace(self.service, buffer_after_minutes=20)).permitted)
    def test_49_disambiguate_same_hour_other_professional(self):
        another = replace(self.slot, professional_id="pro_2", slot_id="vaga_2")
        msg = format_options_message([self.slot, another])
        self.assertIn("profissional pro_1", msg)
        self.assertIn("profissional pro_2", msg)
    def test_50_options_do_not_offer_approval_needed(self):
        service = replace(self.service, requires_human_approval=True)
        self.assertEqual(available_options(self.request, service, {"pro_1":self.professional}, [self.slot], (), now=NOW), [])
    def test_51_expired_slot_not_offered(self):
        self.assertFalse(self.check(now=START+timedelta(hours=1)).permitted)
    def test_52_other_timezone_requested_period(self):
        req = replace(self.request, not_before=START.astimezone(timezone.utc))
        self.assertTrue(self.check(req=req).permitted)


class OtherSpecialtiesTests(unittest.TestCase):
    def test_43_medical_consultation(self):
        service = ServiceProfile("med", "medicina", 30)
        pro = Practitioner("medico", frozenset({"medicina"}))
        req = OfferRequest("med", "pac", True)
        slot = Slot("1", "med", "medico", "u", START, START+timedelta(minutes=30))
        self.assertTrue(evaluate_slot(req,service,pro,slot,[],now=NOW).permitted)
    def test_44_dentistry_equipment(self):
        service = ServiceProfile("tratamento", "odontologia", 60, frozenset({"cadeira_odontologica"}))
        pro = Practitioner("dentista", frozenset({"odontologia"}))
        req = OfferRequest("tratamento", "pac", True)
        slot = Slot("1", "tratamento", "dentista", "u", START, START+timedelta(minutes=60),frozenset({"cadeira_odontologica"}))
        self.assertTrue(evaluate_slot(req,service,pro,slot,[],now=NOW).permitted)
    def test_45_psychology(self):
        service = ServiceProfile("sessao", "psicologia", 50, buffer_after_minutes=10)
        pro = Practitioner("psi", frozenset({"psicologia"}))
        req = OfferRequest("sessao", "pac", True)
        slot = Slot("1", "sessao", "psi", "u", START, START+timedelta(minutes=60))
        self.assertTrue(evaluate_slot(req,service,pro,slot,[],now=NOW).permitted)
    def test_46_aesthetic_human_approval(self):
        service = ServiceProfile("procedimento", "estetica", 75, requires_human_approval=True)
        pro = Practitioner("tec", frozenset({"estetica"}))
        req = OfferRequest("procedimento", "pac", True)
        slot = Slot("1", "procedimento", "tec", "u", START, START+timedelta(minutes=75))
        self.assertTrue(evaluate_slot(req,service,pro,slot,[],now=NOW).requires_human_approval)
    def test_47_nutrition(self):
        service = ServiceProfile("nutri", "nutricao", 60)
        pro = Practitioner("nutri", frozenset({"nutricao"}))
        req = OfferRequest("nutri", "pac", True)
        slot = Slot("1", "nutri", "nutri", "u", START, START+timedelta(minutes=60))
        self.assertTrue(evaluate_slot(req,service,pro,slot,[],now=NOW).permitted)


if __name__ == "__main__": unittest.main()
