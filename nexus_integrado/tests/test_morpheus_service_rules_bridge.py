import unittest
from datetime import datetime, timedelta, timezone
from nexus_adaptacao.morpheus_service_rules_bridge import (
    exact_buffer_minutes, service_profile_from_explicit_fields)
from nexus_adaptacao.rules import Appointment, OfferRequest, Practitioner, Slot, evaluate_slot


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.kw = dict(service_id="test-service", specialty="test-specialty", duration_minutes=30,
                       buffer_before_seconds=60, buffer_after_seconds=120,
                       required_resources=frozenset({"chair"}), minimum_notice_minutes=10,
                       first_visit_allowed=False, requires_human_approval=False)
        self.start = datetime(2031, 5, 2, 10, tzinfo=timezone.utc)

    def decision(self, *, end_minutes=32, appointments=(), request=None, **edits):
        profile = service_profile_from_explicit_fields(**dict(self.kw, **edits))
        return evaluate_slot(request or OfferRequest("test-service", "synthetic", True), profile,
            Practitioner("professional", frozenset({"test-specialty"})),
            Slot("slot", "test-service", "professional", "unit", self.start,
                 self.start + timedelta(minutes=end_minutes), frozenset({"chair"})),
            appointments, now=self.start - timedelta(minutes=10))

    def test_all_representable_buffers_roundtrip_exactly(self):
        for seconds in range(0, 86401, 60):
            self.assertEqual(exact_buffer_minutes(seconds) * 60, seconds)

    def test_every_nonminute_remainder_rejected(self):
        for seconds in [*range(1, 60), *range(61, 120), 86399]:
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                exact_buffer_minutes(seconds)

    def test_invalid_buffer_types_and_bounds(self):
        for value in (None, True, False, 60.0, "60", -60, 86460):
            with self.subTest(value=value), self.assertRaises(ValueError):
                exact_buffer_minutes(value)

    def test_every_input_is_required(self):
        for key in self.kw:
            args = dict(self.kw)
            del args[key]
            with self.subTest(key=key), self.assertRaises(TypeError):
                service_profile_from_explicit_fields(**args)

    def test_mapping_preserves_all_rules(self):
        profile = service_profile_from_explicit_fields(**self.kw)
        self.assertEqual((profile.buffer_before_minutes, profile.buffer_after_minutes), (1, 2))
        for key in set(self.kw) - {"buffer_before_seconds", "buffer_after_seconds"}:
            self.assertEqual(getattr(profile, key), self.kw[key])

    def test_reject_unknown_or_coerced_rules(self):
        for key, value in (("required_resources", None), ("required_resources", []),
                           ("first_visit_allowed", None), ("requires_human_approval", 0),
                           ("duration_minutes", True), ("duration_minutes", 1441),
                           ("minimum_notice_minutes", None), ("minimum_notice_minutes", -1),
                           ("specialty", "")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                service_profile_from_explicit_fields(**dict(self.kw, **{key: value}))

    def test_actual_engine_requires_room_for_after_buffer(self):
        self.assertEqual(self.decision(end_minutes=30).reason, "duracao_ou_intervalo_insuficiente")
        self.assertTrue(self.decision(end_minutes=32).permitted)

    def test_actual_engine_before_buffer_protects_professional(self):
        appointment = Appointment("other", "other-patient", "professional", "other-unit",
            self.start - timedelta(minutes=10), self.start - timedelta(seconds=30))
        self.assertEqual(self.decision(appointments=(appointment,)).reason, "conflito_profissional")

    def test_actual_engine_human_approval_and_first_visit_remain_blocked(self):
        self.assertEqual(self.decision(requires_human_approval=True).reason, "aprovacao_humana_necessaria")
        req = OfferRequest("test-service", "synthetic", True, first_visit=True)
        self.assertEqual(self.decision(request=req).reason, "primeira_consulta_nao_permitida")

    def test_actual_engine_contact_authorization_not_inferred(self):
        req = OfferRequest("test-service", "synthetic", False)
        self.assertEqual(self.decision(request=req).reason, "contato_nao_autorizado")


if __name__ == "__main__":
    unittest.main()
