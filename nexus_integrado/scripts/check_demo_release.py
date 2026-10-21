"""Offline fail-closed smoke gate for Render's fictional NEXUS demonstration.

Intended to run during a FREE sandbox build, before installing dependencies.
No network calls, credentials, backend mutators, patient data or Render API.
This also pins the optional sandbox Blueprint to the reviewed configuration.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
NEXUS = REPO / "nexus_integrado"
if str(NEXUS) not in sys.path:
    sys.path.insert(0, str(NEXUS))

from hosted_demo import application, FIXTURE, ROUTES  # noqa: E402
from hosted_demo_contract import validate_fictional_fixture  # noqa: E402
from hosted_demo_journey import demo_journey_inventory  # noqa: E402

CONFIG_LINES = (
    "previews:",
    "  generation: off",
    "services:",
    "  - type: web",
    "    name: nexus-demo-ficticia",
    "    runtime: python",
    "    plan: free",
    "    branch: feature/nexus-guided-demo-render-blueprint-20261021",
    "    autoDeployTrigger: off",
    "    buildCommand: python nexus_integrado/scripts/check_demo_release.py && pip install -r nexus_integrado/requirements-hosted-demo.txt",
    "    startCommand: gunicorn --chdir nexus_integrado hosted_demo:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30 --limit-request-line 2048 --limit-request-field_size 4096",
    "    healthCheckPath: /healthz",
)


def validate_blueprint_text(text: str) -> None:
    """Allow *only* one free service, manual deployment and no secrets."""
    if not isinstance(text, str):
        raise ValueError("Configuração de sandbox inválida")
    lines = tuple(
        line.rstrip() for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    if lines != CONFIG_LINES:
        raise ValueError("Blueprint diverge da configuração segura revisada")


def _request(path: str, *, method: str = "GET", query: str = "") -> dict:
    outcome = {}
    def start_response(status, headers):
        outcome["status"] = status
        outcome["headers"] = dict(headers)
    outcome["body"] = b"".join(application({
        "PATH_INFO": path, "REQUEST_METHOD": method,
        "QUERY_STRING": query, "wsgi.input": io.BytesIO(b"PRIVATE_CONTENT"),
    }, start_response))
    return outcome


def check_demo_release() -> dict:
    """Run a local release check; return no personal or operational content."""
    validate_blueprint_text(
        (REPO / "render-demo-sandbox.yaml").read_text(encoding="utf-8"))
    validate_fictional_fixture(FIXTURE)
    inventory = demo_journey_inventory()
    if (not inventory["all_static"] or inventory["real_calendar_read"]
            or inventory["patient_information_collected"]
            or inventory["messages_sent"] != 0
            or inventory["bookings_created"] != 0
            or inventory["billing_activated"]
            or inventory["crm_outreach_sent"]):
        raise RuntimeError("Simulação contém operação não permitida")

    allowed = {
        "/", "/style.css", "/robots.txt", "/healthz",
        "/api/demo", "/api/overview", *inventory["routes"],
    }
    if set(ROUTES) != allowed:
        raise RuntimeError("Rota pública não revisada")

    for path in sorted(allowed):
        data = _request(path)
        head = _request(path, method="HEAD")
        post = _request(path, method="POST")
        query = _request(path, query="patient=SHOULD_NOT_BE_ACCEPTED")
        if (data["status"] != "200 OK" or head["status"] != "200 OK"
                or head["body"] or post["status"] != "405 Method Not Allowed"
                or query["status"] != "400 Bad Request"
                or data["headers"].get("Cache-Control") != "no-store"
                or data["headers"].get("X-Frame-Options") != "DENY"
                or "Access-Control-Allow-Origin" in data["headers"]
                or b"PRIVATE_CONTENT" in data["body"]):
            raise RuntimeError("Um endpoint não respeita a fronteira somente leitura")

    health = json.loads(_request("/healthz")["body"])
    if any(health.get(k) is not False for k in (
            "google_connected", "whatsapp_connected",
            "writes_enabled", "production_ready")):
        raise RuntimeError("Falso status de integração")

    overview = json.loads(_request("/api/overview")["body"])
    if (overview.get("real_pilot", {}).get("authorized") is not False
            or overview["real_pilot"].get("verified_external_gates") != 0):
        raise RuntimeError("Status de produção inválido")

    return {
        "passed": True,
        "http_routes_tested": len(allowed),
        "mode": "fictional_readonly_demo",
        "free_plan_only": True,
        "manual_deploy_only": True,
        "external_integrations_verified": False,
        "real_patient_data_used": False,
        "render_service_created": False,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(check_demo_release(), sort_keys=True))
    except Exception as exc:
        print(f"DEMO RELEASE BLOQUEADO: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None
