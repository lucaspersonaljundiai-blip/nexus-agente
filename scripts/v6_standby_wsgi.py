"""Fail-closed public standby for NEXUS V6 test deployment.

This endpoint intentionally cannot ingest patient messages or create Calendar
events. It is a build/startup and routing smoke test ONLY. Operational START
must be implemented by a separately reviewed private, authenticated runner.
No credentials, patient details, or DB data are read. Optional internal\nnetwork reachability test reads ONLY its enable flag and makes one bare TCP\nconnection without authenticating; response routes remain fail-closed.
"""
from http import HTTPStatus
from .v6_internal_network_probe import run_optional_startup_probe

# Opt-in one-shot startup probes run ONLY at process initialization, never
# via public health/Meta routes. Both stay disabled by default. The SQL
# probe only inspects metadata in a READ ONLY transaction under the
# least-privileged V6 role injected by a trusted Render private environment.
# It cannot install migrations, reveal secrets, enable readyz or START V6.
run_optional_startup_probe()


def run_optional_private_db_metadata_probe(environment=None, *, runner=None,
                                           emit=None):
    """Sanitized DB metadata probe without exposing a public admin endpoint."""
    import logging
    import os
    env = os.environ if environment is None else environment
    if env.get("NEXUS_V6_READONLY_PROBE") != "YES":
        return "DISABLED"
    import io
    from .v6_private_db_probe import run as db_probe
    buffer = io.StringIO()
    result = db_probe(environ=env, output=buffer) if runner is None else (
        runner(environ=env, output=buffer))
    # Discard any injected untrusted text from runner; log only one category.
    state = "DB_STRUCTURE_READY_NOT_OPERATIONAL" if result == 0 else (
        "DB_PROBE_DENIED_OR_INCOMPLETE")
    log = logging.getLogger("nexus.v6.db").warning if emit is None else emit
    log("NEXUS_V6_READONLY_DB_PROBE result=%s", state)
    return state


run_optional_private_db_metadata_probe()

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
