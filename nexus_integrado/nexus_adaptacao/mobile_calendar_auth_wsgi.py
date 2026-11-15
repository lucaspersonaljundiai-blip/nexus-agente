"""Dedicated mobile entry point for supervised enrollment and test calendar consent."""
import json
import logging
import os

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

from .google_integration_runtime import (
    CEREMONY_ROUTES, IDENTIFICATION_ROUTES, GoogleIntegrationRuntime, build_ceremony,
)
from .google_operator_ceremony import PAGE, _reply
from .google_operator_login_ui import LOGIN_UI_ROUTES
from .google_service_config_approval_ui import CONFIG_APPROVAL_ROUTES,ENABLE_SETTING as CONFIG_APPROVAL_SETTING
from .google_write_enrollment_runtime import _configuration
from .google_write_enrollment_http import WRITE_ENROLLMENT_ROUTES
from .local_calendar_consent import ROUTES as CONSENT_ROUTES

DSN = "NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN"
READ_CHECK = "/operator/calendar/read/check"
READ_SETTING = "NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED"


def read_enabled():
    return os.environ.get(READ_SETTING) == "1"


def build_mobile_reader(oauth):
    # Reuse the existing authenticated reader and authoritative protected policy.
    # Enabling this host does not provision a policy, grant, or credential.
    from .google_host_read_reader import build_host_reader
    from .google_readonly import _http_get_json
    if not read_enabled():
        raise PermissionError("Mobile READ disabled")
    if os.environ.get('NEXUS_GOOGLE_READ_REFRESH_ENABLED') == '1':
        from .mobile_read_refresh import build_refresh_reader
        return build_refresh_reader(oauth, env=os.environ)
    def page_loader(url, headers):
        if not read_enabled():
            raise PermissionError("Mobile READ disabled")
        return _http_get_json(url, headers)
    return build_host_reader(oauth=oauth, page_loader=page_loader, enabled=True)

PUBLIC_ROUTES = CEREMONY_ROUTES | IDENTIFICATION_ROUTES | CONSENT_ROUTES | WRITE_ENROLLMENT_ROUTES.keys() | LOGIN_UI_ROUTES.keys() | CONFIG_APPROVAL_ROUTES.keys() | {
    "/oauth/google/status", "/oauth/google/start", READ_CHECK,"/operator/pilot/readiness",
}
def configure_private_pilot_connection():
    if os.environ.get(DSN):
        return
    host = os.environ.get("NEXUS_GOOGLE_ENROLLMENT_HOST")
    password = os.environ.get("NEXUS_GOOGLE_ENROLLMENT_PASSWORD")
    if not host or not password:
        logging.getLogger(__name__).warning(
            "Enrollment connection inputs: host_present=%s password_present=%s",
            bool(host), bool(password))
        return
    from urllib.parse import quote, urlsplit
    try:
        address = urlsplit("//" + host)
        if (not address.hostname or address.username is not None or address.password is not None
                or address.path or address.query or address.fragment
                or address.port not in (None, 5432)
                or not all(character.isalnum() or character in ".-" for character in address.hostname)):
            raise ValueError()
    except ValueError:
        logging.getLogger(__name__).warning("Enrollment connection host format invalid")
        return
    os.environ[DSN] = (
        "postgresql://nexus_pilot_runtime_v1:" + quote(password, safe="")
        + "@" + host + "/nexus_whatsapp_inbox_teste"
        + "?sslmode=require&require_auth=scram-sha-256"
    )


configure_private_pilot_connection()


def build_mobile_config_approval():
    """Lazy dedicated approver boundary; no runtime/owner DSN substitution."""
    from .google_service_config_approval_ui import build_service_config_approval_application
    snapshot=tuple(sorted((key,value) for key,value in os.environ.items() if key.startswith('NEXUS_')))
    def guard():
        if tuple(sorted((key,value) for key,value in os.environ.items() if key.startswith('NEXUS_')))!=snapshot:
            raise PermissionError('Configuration approval environment changed')
    return build_service_config_approval_application(os.environ,guard=guard)


runtime = GoogleIntegrationRuntime(os.environ, dsn_setting=DSN,
    read_reader_factory=build_mobile_reader, manual_read_check=read_enabled(),
    config_approval_factory=build_mobile_config_approval if os.environ.get(CONFIG_APPROVAL_SETTING)=='1' else None)

PENDING = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Google Agenda · NEXUS Saúde</title></head><body><main>
<h1>Conectar a agenda de testes</h1><p>O login com o Google aguarda a configuração do piloto.
Você poderá autorizar o acesso por este endereço quando a configuração estiver concluída.</p>
</main></body></html>"""


def scoped_database():
    try:
        config = conninfo_to_dict(os.environ.get(DSN, ""))
    except (ValueError, ProgrammingError):
        return False
    return (config.get("user") == "nexus_pilot_runtime_v1"
            and config.get("dbname") == "nexus_whatsapp_inbox_teste"
            and config.get("require_auth") == "scram-sha-256"
            and config.get("sslmode") in {"require", "verify-ca", "verify-full"})


def log_enrollment_configuration():
    required = (
        DSN, "NEXUS_GOOGLE_CLIENT_ID", "NEXUS_GOOGLE_CLIENT_SECRET",
        "NEXUS_GOOGLE_ORIGIN", "NEXUS_GOOGLE_ENCRYPTION_KEY_B64",
        "NEXUS_GOOGLE_INDEX_KEY_B64",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if os.environ.get("NEXUS_GOOGLE_ENROLLMENT_ENABLED") != "1":
        missing.append("NEXUS_GOOGLE_ENROLLMENT_ENABLED")
    if missing:
        logging.getLogger(__name__).warning("Enrollment configuration pending: %s", ", ".join(missing))
    elif not scoped_database():
        logging.getLogger(__name__).warning("Enrollment configuration pending: invalid scoped database settings")
    else:
        try:
            build_ceremony(os.environ)
        except (ValueError, KeyError):
            logging.getLogger(__name__).warning("Enrollment configuration pending: invalid ceremony settings")


log_enrollment_configuration()


def application(environ, start_response):
    path = environ.get("PATH_INFO")
    method = environ.get("REQUEST_METHOD")
    if path in WRITE_ENROLLMENT_ROUTES and os.environ.get('NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED') != '1':
        return _reply(start_response, '404 Not Found', {'error': 'not_found'})
    if path == READ_CHECK and not read_enabled():
        return _reply(start_response, "404 Not Found", {"error": "not_found"})
    if path == "/healthz" and method == "GET":
        return _reply(start_response, "200 OK", {"alive": True})
    if path not in PUBLIC_ROUTES and path != "/":
        return _reply(start_response, "404 Not Found", {"error": "not_found"})
    host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if (not host or environ.get("HTTP_HOST") != host
            or environ.get("wsgi.url_scheme") != "https"
            or os.environ.get("NEXUS_GOOGLE_ORIGIN") != "https://" + host):
        return _reply(start_response, "400 Bad Request", {"error": "invalid_origin"})
    if path == "/" or path == PAGE:
        if method != "GET":
            return _reply(start_response, "405 Method Not Allowed", {"error": "method_not_allowed"})
        if not scoped_database():
            return _reply(start_response, "200 OK" if path == "/" else "503 Service Unavailable", PENDING, "text/html; charset=utf-8")
        try:
            ceremony = build_ceremony(os.environ)
        except (ValueError, KeyError):
            return _reply(start_response, "200 OK" if path == "/" else "503 Service Unavailable", PENDING, "text/html; charset=utf-8")
        return ceremony(dict(environ, PATH_INFO=PAGE), start_response)
    if not scoped_database():
        return _reply(start_response, "503 Service Unavailable", {"error": "configuration_pending"})
    if path=="/operator/pilot/readiness":
        from .operator_local_readiness import application as local_readiness
        return local_readiness(environ,start_response,runtime=runtime,env=os.environ)
    if path in CONSENT_ROUTES or path in WRITE_ENROLLMENT_ROUTES or path in {"/oauth/google/status", "/oauth/google/start", READ_CHECK}:
        if path not in {"/operator/login", "/operator/login/start", "/operator/login/callback"}:
            try:
                bindings = json.loads(os.environ.get("NEXUS_GOOGLE_BINDINGS_JSON", "[]"))
                expected = os.environ["NEXUS_GOOGLE_TEST_CALENDAR_ID"]
                if not (expected and isinstance(bindings, list) and len(bindings) == 1
                        and isinstance(bindings[0], list) and len(bindings[0]) == 4
                        and bindings[0][2] == expected):
                    raise ValueError()
                if path in WRITE_ENROLLMENT_ROUTES:
                    mappings, _, _, _ = _configuration(os.environ, DSN)
                    if set(mappings) != {tuple(bindings[0])}:
                        raise ValueError()
            except (ValueError, KeyError, TypeError):
                return _reply(start_response, "503 Service Unavailable", {"error": "calendar_binding_pending"})
    return runtime(environ, start_response)


