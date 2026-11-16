"""One-shot, no-credentials TCP connectivity check INSIDE the Render V6 standby.

This is intentionally NOT a database authentication/query, migration, OAuth,
or operational readiness proof. It opens one TCP socket to the already known
test-PostgreSQL internal hostname and port, then closes it. Never accepts a
host or port from a webhook, request, external URL, or environment variable.
Never prints credentials, DNS answers, network details, hostnames or exceptions.
"""
import logging
import os
import socket
from contextlib import closing

# Established by the existing NEXUS test inbox service in this repository.
_TEST_DATABASE_HOST = "dpg-dbqggalbedkc73dhkn30-a"
_TEST_DATABASE_PORT = 5432


def probe_test_db_network(*, dial=None):
    """Return only a categorical network result; no Postgres data is read."""
    dial = socket.create_connection if dial is None else dial
    try:
        with closing(dial((_TEST_DATABASE_HOST, _TEST_DATABASE_PORT), 2.5)):
            return "TCP_REACHABLE_NOT_AUTHENTICATED"
    except (OSError, TimeoutError):
        return "NETWORK_UNAVAILABLE"
    except Exception:
        return "NETWORK_UNAVAILABLE"


def run_optional_startup_probe(environment=None, *, dial=None, emit=None):
    """Opt in only through explicitly configured private Render ENV.

    Disabled in CI, local testing, and normal standby by default. Logs one
    sanitized line; the HTTP health, ready and webhook responses are unchanged.
    """
    environment = os.environ if environment is None else environment
    if environment.get("NEXUS_V6_INTERNAL_TCP_PROBE") != "YES":
        return "DISABLED"
    result = probe_test_db_network(dial=dial)
    emitter = logging.getLogger("nexus.v6.network").warning if emit is None else emit
    emitter("NEXUS_V6_INTERNAL_TCP_PROBE result=%s", result)
    return result
