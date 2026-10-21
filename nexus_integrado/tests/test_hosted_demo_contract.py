"""Adversarial safety checks for the publicly hostable NEXUS demo fixture.

This module deliberately uses only fake records and stdlib, no network or
tokens. Any new extra field, including plausible patient data, must fail.
"""
from __future__ import annotations

from copy import deepcopy
import io
import json
import unittest

from hosted_demo import application, FIXTURE, OVERVIEW, PAGE
from hosted_demo_contract import (
    build_fictional_overview, validate_fictional_fixture,
)


def changed(callback):
    doc = deepcopy(FIXTURE)
    callback(doc)
    return doc


class FictionalFixtureContractTests(unittest.TestCase):
    def test_checked_fixture_is_accepted(self):
        self.assertEqual(validate_fictional_fixture(deepcopy(FIXTURE)), FIXTURE)

    def test_top_level_patient_name_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(patient_name="REDACTED")))

    def test_top_level_phone_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(phone_number="000000000")))

    def test_top_level_token_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(access_token="not-a-token")))

    def test_nested_extra_calendar_field_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(email="nobody@example.invalid")))

    def test_calendar_clinic_identifier_is_synthetic_only(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(clinic_id="real_clinic")))

    def test_claiming_google_provider_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(provider="google")))

    def test_claiming_google_verified_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(verified_by_google_here=True)))

    def test_booking_enabled_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(booking_performed=True)))

    def test_missing_refresh_requirements_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["calendar"].update(
                    requires_fresh_provider_read_before_second_click=False)))

    def test_second_click_must_not_happen(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(second_click_performed=True)))

    def test_real_patient_confirmation_must_remain_zero(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(patients_confirmed=1)))

    def test_messages_cannot_be_sent(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(messages_sent=1)))

    def test_billable_patients_cannot_be_claimed(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(billable_patients=1)))

    def test_contacting_clinics_not_allowed(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(real_leads_contacted=1)))

    def test_boolean_is_not_valid_zero_count(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(invoices_issued=False)))

    def test_real_slot_identifier_rejected(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(choice_slot_ids=["different_slot"])))

    def test_patient_contact_cannot_enter_briefing(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["briefing_keys"].append("patient_contact")))

    def test_unhashable_briefing_key_rejected_cleanly(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["briefing_keys"].__setitem__(0, ["sensitive"])))

    def test_invoice_blockers_cannot_be_removed(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(month_close_blockers=[])))

    def test_unhashable_invoice_blocker_rejected_cleanly(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d["month_close_blockers"].append(["bad"])))

    def test_simulated_price_never_uses_suspicious_text(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(founder_simulated_brl="R$ 300 <script>")))

    def test_fake_demo_must_remain_explicit(self):
        with self.assertRaises(ValueError):
            validate_fictional_fixture(changed(
                lambda d: d.update(demo="production")))

    def test_five_front_overview_no_real_actions(self):
        data = build_fictional_overview(FIXTURE)
        self.assertEqual(
            set(data),
            {"mode", "all_data_fictional", "security", "agenda",
             "integrations", "billing", "acquisition", "real_pilot"})
        self.assertFalse(data["security"]["real_operator_authenticated"])
        self.assertFalse(data["security"]["production_authorized"])
        self.assertFalse(data["integrations"]["google_connected"])
        self.assertFalse(data["integrations"]["whatsapp_connected"])
        self.assertEqual(data["agenda"]["google_events_written"], 0)
        self.assertEqual(data["billing"]["billable_patients"], 0)
        self.assertEqual(data["billing"]["invoices_issued"], 0)
        self.assertEqual(data["acquisition"]["real_clinics_contacted"], 0)
        self.assertFalse(data["real_pilot"]["authorized"])
        self.assertEqual(data["real_pilot"]["verified_external_gates"], 0)
        self.assertEqual(data["real_pilot"]["external_gates_total"], 9)


class HardenedHostedRoutesTests(unittest.TestCase):
    def request(self, path="/api/overview", method="GET", query=""):
        result = {}
        def start(status, headers):
            result["status"] = status
            result["headers"] = dict(headers)
        result["body"] = b"".join(application({
            "PATH_INFO": path, "QUERY_STRING": query,
            "REQUEST_METHOD": method,
            "wsgi.input": io.BytesIO(b"patient-name-should-never-be-read"),
        }, start))
        return result

    def test_status_endpoint_matches_allowlisted_fixture(self):
        response = self.request()
        self.assertEqual(response["status"], "200 OK")
        self.assertEqual(json.loads(response["body"]),json.loads(OVERVIEW))

    def test_status_endpoint_explicitly_marks_synthetic_source(self):
        response = self.request()
        body=json.loads(response["body"])
        self.assertTrue(body["all_data_fictional"])
        self.assertEqual(body["security"]["clinic"], "synthetic_only")

    def test_all_write_methods_rejected_on_new_route(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(
                    self.request(method=method)["status"],
                    "405 Method Not Allowed")

    def test_query_strings_do_not_leak_on_new_route(self):
        response = self.request(query="patient_name=secret")
        self.assertEqual(response["status"], "400 Bad Request")
        self.assertNotIn(b"secret", response["body"])

    def test_post_body_is_not_reflected(self):
        self.assertNotIn(b"patient-name-should-never-be-read",
                         self.request()["body"])

    def test_head_does_not_return_sensitive_payload(self):
        response = self.request(method="HEAD")
        self.assertEqual(response["body"], b"")
        self.assertEqual(response["headers"]["Cache-Control"], "no-store")

    def test_unknown_sensitive_route_unavailable(self):
        for route in ("/patients", "/login", "/webhooks",
                      "/oauth/callback", "/api/billing"):
            with self.subTest(route=route):
                self.assertEqual(self.request(path=route)["status"],
                                 "404 Not Found")

    def test_html_labels_are_explicitly_fictional(self):
        self.assertIn(b"DEMONSTRA", PAGE)
        self.assertIn(b"fict", PAGE.lower())
        self.assertIn(b"/api/overview", PAGE)

    def test_every_response_blocks_indexing_and_embedding(self):
        for path in ("/", "/api/overview", "/healthz", "/api/demo"):
            with self.subTest(path=path):
                r=self.request(path=path)
                self.assertEqual(r["headers"]["X-Frame-Options"],"DENY")
                self.assertEqual(r["headers"]["X-Robots-Tag"],"noindex, nofollow")
                self.assertEqual(r["headers"]["Cache-Control"],"no-store")
                self.assertNotIn("Access-Control-Allow-Origin",r["headers"])

    def test_api_overview_has_no_user_contact_or_briefing(self):
        payload=json.loads(self.request()["body"])
        raw=json.dumps(payload, ensure_ascii=False)
        for word in ("motivo_consulta", "quais_exames", "telefone",
                     "patient_name", "contact_reference", "access_token"):
            self.assertNotIn(word,raw)


if __name__ == "__main__":
    unittest.main()
