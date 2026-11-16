"""Fail-closed public standby for NEXUS V6 test deployment.

This endpoint intentionally cannot ingest patient messages or create Calendar
events. It is a build/startup and routing smoke test ONLY. Operational START
must be implemented by a separately reviewed private, authenticated runner.
No credentials, patient details, or DB data are read. Optional internal\nnetwork reachability test reads ONLY its enable flag and makes one bare TCP\nconnection without authenticating; response routes remain fail-closed.
"""
from http import HTTPStatus
from .v6_internal_network_probe import run_optional_startup_probe

# This is a one-time optional startup diagnostic, never a request route.
run_optional_startup_probe()

MAX_PATH = 256


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "")
    path = environ.get("PATH_INFO", "")
    if type(path) is not str or len(path) > MAX_PATH:
        status = HTTPStatus.NOT_FOUND
    elif method in ("GET", "HEAD") and path == "/healthz":
        status = HTTPStatus.OK
    elif method in ("GET", "HEAD") and path == "/readyz":
        status = HTTPStatus.SERVICE_UNAVAILABLE
    elif path == "/webhooks/whatsapp" and method in ("GET", "POST", "HEAD"):
        status = HTTPStatus.SERVICE_UNAVAILABLE
    else:
        status = HTTPStatus.NOT_FOUND

    if status is HTTPStatus.OK:
        body = b"V6_STANDBY_ALIVE_NOT_READY\n"
    elif status is HTTPStatus.SERVICE_UNAVAILABLE:
        body = b"V6_TEST_NOT_AUTHORIZED\n"
    else:
        body = b"NOT_FOUND\n"
    start_response(f"{status.value} {status.phrase}", [
        ("Content-Type", "text/plain; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    ])
    return [b"" if method == "HEAD" else body]
