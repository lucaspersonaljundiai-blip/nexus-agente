"""Pure structural test vectors; not Meta, PostgreSQL, patient or E2E tests."""
import copy
import unittest

from trinity_contact_request_review_contract import check_pilot_contact_request_packet


def fixture():
    request = dict(clinic_id="pilot-clinic", channel_ref="test-whatsapp",
                   contact_ref="sender-pseudonym", request_ref="request-new-1",
                   patient_ref="prospective-1", patient_state="unverified_prospective",
                   acting_for="self", operation="create")
    offer = {field: request[field] for field in (
        "clinic_id", "channel_ref", "contact_ref", "request_ref", "patient_ref")}
    offer.update(offer_ref="offer-1", service_ref="service-1", slot_ref="slot-1")
    confirmation = {field: request[field] for field in (
        "clinic_id", "channel_ref", "contact_ref", "request_ref", "patient_ref")}
    confirmation.update(offer_ref="offer-1", inbound_event_ref="event-1",
                        source_message_ref="message-1", patient_action="explicit_confirm")
    return request, offer, confirmation


class ContactRequestReviewTests(unittest.TestCase):
    def check(self, triplet):
        return check_pilot_contact_request_packet(
            request=triplet[0], offer=triplet[1], confirmation=triplet[2])

    def test_valid_fictitious_self_booking_shape_is_not_authority(self):
        self.assertIsNone(self.check(fixture()))

    def test_contact_switch_during_offer_or_confirmation_fails(self):
        for phase in (1, 2):
            with self.subTest(phase=phase):
                x = fixture(); x[phase]["contact_ref"] = "another-sender"
                with self.assertRaisesRegex(ValueError, "binding differs"):
                    self.check(x)

    def test_cross_clinic_channel_request_and_patient_mixups_fail(self):
        for phase in (1, 2):
            for field in ("clinic_id", "channel_ref", "request_ref", "patient_ref"):
                with self.subTest(phase=phase, field=field):
                    x = fixture(); x[phase][field] = "mismatch"
                    with self.assertRaisesRegex(ValueError, "binding differs"):
                        self.check(x)

    def test_proxy_existing_patient_and_noncreate_refused(self):
        for field, value in (("acting_for", "third_party"),
                             ("patient_state", "clinically_verified"),
                             ("operation", "reschedule"), ("operation", "cancel")):
            with self.subTest(field=field, value=value):
                x = fixture(); x[0][field] = value
                with self.assertRaises(ValueError): self.check(x)

    def test_explicit_confirmation_and_offer_binding_required(self):
        for field, value in (("patient_action", "maybe"),
                             ("patient_action", "CONFIRMAR"),
                             ("offer_ref", "different-offer")):
            with self.subTest(field=field):
                x = fixture(); x[2][field] = value
                with self.assertRaisesRegex(ValueError, "offer-bound"):
                    self.check(x)

    def test_reject_extra_or_missing_fields_in_all_packets(self):
        for phase in (0, 1, 2):
            with self.subTest(phase=phase):
                x = fixture(); x[phase]["forwarded_sender"] = "somebody"
                with self.assertRaises(ValueError): self.check(x)
                x = fixture(); del x[phase]["contact_ref"]
                with self.assertRaises(ValueError): self.check(x)

    def test_reject_empty_control_boolean_or_malformed_values(self):
        for invalid in ("", "has space", "\n", True, None, 123, "x" * 251):
            with self.subTest(invalid=repr(invalid)):
                x = fixture(); x[2]["inbound_event_ref"] = invalid
                with self.assertRaises(ValueError): self.check(x)

    def test_contact_is_not_patient_or_request_alias(self):
        for dest, value in (("patient_ref", "sender-pseudonym"),
                            ("request_ref", "sender-pseudonym"),
                            ("patient_ref", "request-new-1")):
            with self.subTest(dest=dest):
                x = fixture()
                for phase in (0, 1, 2): x[phase][dest] = value
                with self.assertRaisesRegex(ValueError, "aliases"):
                    self.check(x)
        x = fixture(); x[1]["offer_ref"] = "request-new-1"
        x[2]["offer_ref"] = "request-new-1"
        with self.assertRaisesRegex(ValueError, "aliases"): self.check(x)

    def test_distinct_transport_event_and_message_receipts(self):
        x = fixture(); x[2]["source_message_ref"] = "event-1"
        with self.assertRaisesRegex(ValueError, "distinct"): self.check(x)

    def test_forged_but_matching_packets_can_pass_shape_only(self):
        x = fixture()
        for phase in (0, 1, 2): x[phase]["contact_ref"] = "forged-untrusted"
        self.assertIsNone(self.check(x))  # no signature or trusted DB read!


if __name__ == "__main__":
    unittest.main()
