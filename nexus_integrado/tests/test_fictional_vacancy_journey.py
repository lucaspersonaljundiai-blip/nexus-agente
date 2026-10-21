"""Offline-only tests for the fictional cancellation / vacancy demonstration.

No patient, clinic or calendar is ever consulted. All route paths are static.
"""
from __future__ import annotations

import io
import unittest

from hosted_demo import application, DEMO, HEALTH
from hosted_demo_journey import build_journey_routes, demo_journey_inventory


def _request(path, *, method="GET", query="", body=b"NEVER_ECHO_PERSONAL_DATA"):
    observed = {}

    def respond(status, headers):
        observed["status"] = status
        observed["headers"] = dict(headers)

    observed["body"] = b"".join(application(
        {"PATH_INFO": path, "REQUEST_METHOD": method,
         "QUERY_STRING": query, "wsgi.input": io.BytesIO(body)}, respond))
    return observed


class FictionalVacancyJourneyTests(unittest.TestCase):
    def test_vacancy_inventory_contains_twelve_fixed_pages(self):
        inventory = demo_journey_inventory()
        paths = [p for p in inventory["routes"] if p.startswith("/simulacao/vaga")]
        self.assertEqual(len(paths), 12)
        self.assertEqual(set(paths), set(build_journey_routes()) &
                         set(paths))
        self.assertTrue(inventory["all_static"])

    def test_entry_page_explains_fictional_cancellation(self):
        result = _request("/simulacao/vaga")
        self.assertEqual(result["status"], "200 OK")
        self.assertIn("cancelamento".encode(), result["body"])
        self.assertIn(b"/simulacao/vaga/dia", result["body"])
        self.assertIn(b"/simulacao/vaga/horario", result["body"])
        self.assertIn(b"/simulacao/vaga/livre", result["body"])

    def test_vacancy_entry_accessible_from_pricing_journey(self):
        self.assertIn(b'href="/simulacao/vaga"',
                      _request("/simulacao/clinica")["body"])

    def test_day_first_routes_limit_to_chosen_day(self):
        for day in "ab":
            with self.subTest(day=day):
                body = _request(f"/simulacao/vaga/dia-{day}")["body"]
                for hour in ("09", "14"):
                    self.assertIn(f"/simulacao/vaga/revisar-{day}-{hour}".encode(),
                                  body)
                other = "b" if day == "a" else "a"
                self.assertNotIn(f"/simulacao/vaga/revisar-{other}-09".encode(),
                                 body)

    def test_time_first_routes_limit_to_chosen_hour(self):
        for hour in ("09", "14"):
            with self.subTest(hour=hour):
                body = _request(f"/simulacao/vaga/hora-{hour}")["body"]
                for day in "ab":
                    self.assertIn(f"/simulacao/vaga/revisar-{day}-{hour}".encode(),
                                  body)
                opposite = "14" if hour == "09" else "09"
                self.assertNotIn(f"/simulacao/vaga/revisar-a-{opposite}".encode(),
                                 body)

    def test_free_preference_lists_four_example_combinations(self):
        body = _request("/simulacao/vaga/livre")["body"]
        for day in "ab":
            for hour in ("09", "14"):
                self.assertIn(
                    f'/simulacao/vaga/revisar-{day}-{hour}'.encode(), body)

    def test_every_review_requires_future_permission_and_confirmation(self):
        for day in "ab":
            for hour in ("09", "14"):
                with self.subTest(day=day, hour=hour):
                    body = _request(
                        f"/simulacao/vaga/revisar-{day}-{hour}")["body"]
                    for word in ("permissão de contato", "verificar novamente",
                                 "confirmação explícita", "NÃO uma confirmação"):
                        self.assertIn(word.encode(), body)
                    self.assertIn(b"/simulacao/briefing", body)

    def test_all_vacancy_pages_are_fictional_and_not_forms(self):
        for path, (_, html) in build_journey_routes().items():
            if not path.startswith("/simulacao/vaga"):
                continue
            with self.subTest(path=path):
                self.assertIn(b"SEM DADOS REAIS", html)
                self.assertIn(b"SIMULA", html)
                for prohibited in (
                        b"<script", b"<form", b"<input", b"javascript:",
                        b"http://", b"https://", b"fetch(", b"onclick="):
                    self.assertNotIn(prohibited, html.lower())

    def test_no_write_method_ever_accepted(self):
        for path in build_journey_routes():
            if not path.startswith("/simulacao/vaga"):
                continue
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                with self.subTest(path=path, method=method):
                    result = _request(path, method=method)
                    self.assertEqual(result["status"], "405 Method Not Allowed")
                    self.assertNotIn(b"NEVER_ECHO_PERSONAL_DATA", result["body"])

    def test_query_data_rejected_not_reflected(self):
        for path in build_journey_routes():
            if path.startswith("/simulacao/vaga"):
                result = _request(path, query="patient=NEVER_ECHO_PERSONAL_DATA")
                self.assertEqual(result["status"], "400 Bad Request")
                self.assertNotIn(b"NEVER_ECHO_PERSONAL_DATA", result["body"])

    def test_head_has_no_body_and_no_cache(self):
        for path in build_journey_routes():
            if path.startswith("/simulacao/vaga"):
                result = _request(path, method="HEAD")
                self.assertEqual(result["status"], "200 OK")
                self.assertEqual(result["body"], b"")
                self.assertEqual(result["headers"]["Cache-Control"], "no-store")
                self.assertEqual(result["headers"]["X-Frame-Options"], "DENY")

    def test_only_known_vacancy_routes(self):
        for candidate in ("/simulacao/vaga/confirmar",
                          "/simulacao/vaga/paciente/1",
                          "/simulacao/vaga/ligar", "/simulacao/vaga/webhook",
                          "/simulacao/vaga/revisar-c-08"):
            with self.subTest(path=candidate):
                self.assertEqual(_request(candidate)["status"], "404 Not Found")

    def test_existing_fixture_and_health_never_change(self):
        self.assertIn(b'"production_ready": false', HEALTH)
        self.assertIn(b'"billable_patients": 0', DEMO)
        self.assertIn(b'"google_events_written": 0', DEMO)
        self.assertIn(b'"real_leads_contacted": 0', DEMO)
        self.assertIn(b'"invoices_issued": 0', DEMO)
        inventory = demo_journey_inventory()
        for flag in ("real_calendar_read", "patient_information_collected",
                     "billing_activated", "crm_outreach_sent"):
            self.assertFalse(inventory[flag])
        self.assertEqual(inventory["messages_sent"], 0)
        self.assertEqual(inventory["bookings_created"], 0)


    def test_offline_release_gate_covers_every_public_endpoint(self):
        from scripts.check_demo_release import check_demo_release
        result = check_demo_release()
        self.assertTrue(result["passed"])
        self.assertEqual(result["http_routes_tested"], 32)
        self.assertFalse(result["external_integrations_verified"])
        self.assertFalse(result["render_service_created"])


if __name__ == "__main__":
    unittest.main()
