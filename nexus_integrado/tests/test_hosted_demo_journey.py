"""No-secrets tests for the fully static guided NEXUS five-fronts demo."""
from __future__ import annotations

import io
from pathlib import Path
import unittest

from hosted_demo import application, DEMO, HEALTH
from hosted_demo_journey import build_journey_routes, demo_journey_inventory


def request(path="/simulacao", *, method="GET", query="", body=b"patient-content-should-not-be-read"):
    result = {}
    def start(status, headers):
        result["status"], result["headers"] = status, dict(headers)
    result["body"] = b"".join(application(
        {"PATH_INFO":path, "REQUEST_METHOD":method, "QUERY_STRING":query,
         "wsgi.input":io.BytesIO(body)}, start))
    return result


class GuidedFictionalDemoTests(unittest.TestCase):
    def test_start_route_is_accessible_as_html(self):
        result=request()
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(result["headers"]["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("Qual é sua preferência?".encode(), result["body"])

    def test_initial_menu_shows_day_and_time_preference(self):
        body=request()["body"]
        self.assertIn(b"/simulacao/dia",body)
        self.assertIn(b"/simulacao/horario",body)
        self.assertIn(b"/simulacao/livre",body)

    def test_day_first_selection_offers_times(self):
        body=request("/simulacao/dia-a")["body"]
        self.assertIn(b"/simulacao/revisar-a-09",body)
        self.assertIn(b"/simulacao/revisar-a-14",body)
        self.assertNotIn(b"/simulacao/revisar-b-09",body)

    def test_time_first_selection_offers_days(self):
        body=request("/simulacao/hora-09")["body"]
        self.assertIn(b"/simulacao/revisar-a-09",body)
        self.assertIn(b"/simulacao/revisar-b-09",body)
        self.assertNotIn(b"/simulacao/revisar-a-14",body)

    def test_all_review_pages_warn_without_booking(self):
        for day in "ab":
            for hour in ("09","14"):
                with self.subTest(day=day,hour=hour):
                    data=request(f"/simulacao/revisar-{day}-{hour}")
                    self.assertEqual(data["status"],"200 OK")
                    self.assertIn(b"NADA DISSO ACONTECE AQUI",data["body"])
                    self.assertIn(b"/simulacao/briefing",data["body"])

    def test_professional_briefing_contains_only_three_info_types(self):
        body=request("/simulacao/briefing")["body"]
        # Check just the briefing paragraph; navigation and page warnings are separate.
        briefing=body.split(b"<section><p>",1)[1].split(b"</p>",1)[0]
        for required in ("Motivo da consulta:", "Primeira consulta ou retorno:",
                         "Exames:", "ultrassonografia abdominal"):
            self.assertIn(required.encode(),briefing)
        # Each clinical item is labelled as a separate fictional example.
        self.assertEqual(briefing.count(b"(exemplo fict"),3)
        for forbidden in ("CPF:", "Nome do paciente:", "Telefone:", "Endereço:",
                          "Histórico:", "Observações:", "Cadastro:"):
            self.assertNotIn(forbidden.encode(),briefing)

    def test_pricing_page_describes_per_clinic_no_official_prices(self):
        body=request("/simulacao/clinica")["body"]
        self.assertIn(b"assinatura por cl",body)
        self.assertIn(b"pacientes",body)
        self.assertIn("NÃO".encode(),body)
        self.assertNotIn(b"R$ 697",body)
        self.assertNotIn(b"R$ 1.197",body)

    def test_every_path_is_finite_and_internal(self):
        routes=build_journey_routes()
        self.assertEqual(len(routes),14)
        self.assertEqual(set(routes),set(demo_journey_inventory()["routes"]))
        for path, (content_type, body) in routes.items():
            with self.subTest(path=path):
                self.assertTrue(path.startswith("/simulacao"))
                self.assertEqual(content_type,"text/html; charset=utf-8")
                self.assertTrue(body.startswith(b"<!doctype html>"))
                self.assertNotIn(b"<script",body)
                self.assertNotIn(b"<form",body)
                self.assertNotIn(b"javascript:",body)
                self.assertNotIn(b"https://",body)
                self.assertNotIn(b"http://",body)

    def test_all_routes_explicitly_state_fictional(self):
        for path in build_journey_routes():
            with self.subTest(path=path):
                result=request(path)
                self.assertIn(b"SIMULA", result["body"])
                self.assertIn(b"SEM DADOS REAIS",result["body"])
                self.assertIn(b"Google",result["body"])

    def test_head_never_returns_body(self):
        for path in build_journey_routes():
            with self.subTest(path=path):
                result=request(path,method="HEAD")
                self.assertEqual(result["status"],"200 OK")
                self.assertEqual(result["body"],b"")

    def test_no_mutations_any_route(self):
        for path in build_journey_routes():
            for method in ("POST","PUT","DELETE","PATCH"):
                with self.subTest(path=path,method=method):
                    result=request(path,method=method)
                    self.assertEqual(result["status"],"405 Method Not Allowed")

    def test_query_rejected_on_all_demo_pages(self):
        for path in build_journey_routes():
            with self.subTest(path=path):
                self.assertEqual(request(path,query="name=someone")["status"],
                                 "400 Bad Request")

    def test_non_allowlisted_dynamic_routes_rejected(self):
        for path in ("/simulacao/clinica/billing",
                     "/simulacao/confirmar", "/simulacao/revisar-c-18",
                     "/simulacao/paciente", "/simulacao/../secret"):
            with self.subTest(path=path):
                self.assertEqual(request(path)["status"],"404 Not Found")

    def test_html_never_echoes_untrusted_post_body(self):
        marker=b"patient-content-should-not-be-read"
        for path in build_journey_routes():
            self.assertNotIn(marker,request(path,body=marker)["body"])

    def test_no_handler_reads_cookies(self):
        # Immutable pages do not accept a session, even in cookies.
        self.assertNotIn(b"cookie",request()["body"].lower())
        self.assertNotIn(b"session",request()["body"].lower())

    def test_no_real_patient_or_calendar_data_inventory(self):
        inventory=demo_journey_inventory()
        self.assertTrue(inventory["all_static"])
        self.assertFalse(inventory["real_calendar_read"])
        self.assertFalse(inventory["patient_information_collected"])
        self.assertEqual(inventory["messages_sent"],0)
        self.assertEqual(inventory["bookings_created"],0)
        self.assertFalse(inventory["billing_activated"])
        self.assertFalse(inventory["crm_outreach_sent"])

    def test_original_json_fixture_preserved(self):
        # A guided journey is a separate illustration, not new availability.
        self.assertIn(b'"choice_slot_ids": ["slotA"]',DEMO.replace(b"\n",b" "))
        self.assertIn(b'"production_ready": false',HEALTH)

    def test_root_page_links_to_fictional_journey(self):
        self.assertIn(b'href="/simulacao"',request("/")["body"])

    def test_cache_and_frame_security_on_all_demo_pages(self):
        for path in build_journey_routes():
            with self.subTest(path=path):
                headers=request(path)["headers"]
                self.assertEqual(headers["Cache-Control"],"no-store")
                self.assertEqual(headers["X-Frame-Options"],"DENY")
                self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
                self.assertEqual(headers["X-Robots-Tag"],"noindex, nofollow")

    def test_no_database_or_external_providers_imported(self):
        file=Path(__file__).resolve().parents[1]/"hosted_demo_journey.py"
        source=file.read_text()
        for forbidden in ("import sqlite3", "import requests","from google",
                          "from meta","import urllib.request","import os\n",
                          "open(", "input(", "eval(", "exec("):
            self.assertNotIn(forbidden, source)


if __name__=="__main__":
    unittest.main()
