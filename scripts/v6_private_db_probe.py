"""Private V6 TEST database preflight: metadata only, never a deploy gate.

Run only inside an already-authorized private Render shell/worker:
    NEXUS_V6_READONLY_PROBE=YES python -m scripts.v6_private_db_probe

The DSN is read from a secure runtime environment variable, never argv or
stdout. This module cannot start V6, alter an ACL, run SQL migrations, access
patient rows, invoke Google/Meta, or authorize a WhatsApp test.
"""
import json
import os
import sys
from urllib.parse import unquote, urlsplit, parse_qs

# This is a fixed private Render TEST binding. No caller-selected host,
# database, login role or PostgreSQL service files. A false negative is safe:
# the operator may then correct the authorized private connection.
_INTERNAL_DB_HOST = "dpg-dbqggalbedkc73dhkn30-a"
_RUNTIME_ROLE = "nexus_v6_runtime"


def approved_private_test_dsn(dsn):
    """Reject external/privileged/ambiguous database connections before I/O."""
    if (type(dsn) is not str or not 1 <= len(dsn) <= 8192
            or any(ord(char) < 33 or ord(char) == 127 for char in dsn)):
        return False
    try:
        parsed = urlsplit(dsn)
        query = parse_qs(parsed.query, strict_parsing=True)
        if parsed.scheme not in ("postgres", "postgresql"):
            return False
        if (parsed.hostname not in (
                _INTERNAL_DB_HOST, _INTERNAL_DB_HOST + ".internal")
                or parsed.port not in (None, 5432)
                or unquote(parsed.username or "") != _RUNTIME_ROLE
                or not parsed.password or parsed.fragment
                or unquote(parsed.path) != "/" + EXPECTED_DATABASE):
            return False
        if set(query).difference({"sslmode"}):
            return False
        if "sslmode" in query and query["sslmode"] not in (
                ["require"], ["verify-ca"], ["verify-full"]):
            return False
        return True
    except (ValueError, TypeError):
        return False


from .v6_private_db_readiness import inspect_private_v6_db

# The explicit EXISTING test database, not a dynamically selected DB.
EXPECTED_DATABASE = "nexus_whatsapp_inbox_teste"
_KEYS = (
    "db_binding_verified", "schema_present", "structure_verified",
    "permissions_verified", "least_privilege_verified", "ready_for_review",
    "google_oauth_verified", "meta_delivery_verified", "v6_deployed",
)


def run(*, environ=None, connect_factory=None, output=None):
    env = os.environ if environ is None else environ
    out = sys.stdout if output is None else output
    report = {key: False for key in _KEYS}

    # Refuse by default. No command-line DSN or alternate database override.
    if (env.get("NEXUS_V6_READONLY_PROBE") == "YES"
            and type(env.get("NEXUS_V6_PRIVATE_DATABASE_URL")) is str
            and approved_private_test_dsn(env["NEXUS_V6_PRIVATE_DATABASE_URL"])):
        try:
            if connect_factory is None:
                import psycopg
                dsn = env["NEXUS_V6_PRIVATE_DATABASE_URL"]

                # Require encrypted private PostgreSQL transport.
                # Preserve an explicitly stronger verify-ca/verify-full mode.
                tls_mode = parse_qs(urlsplit(dsn).query).get(
                    "sslmode", ["require"])[0]

                def connect_factory():
                    return psycopg.connect(
                        dsn, autocommit=False, connect_timeout=5,
                        sslmode=tls_mode)
            inspected = inspect_private_v6_db(
                connect_factory, expected_database=EXPECTED_DATABASE)
            # Only known booleans are permitted in logs; no DSN, SQL or
            # exception message can leave this process.
            if type(inspected) is dict:
                report = {k: inspected.get(k) is True for k in _KEYS}
        except Exception:
            pass
    out.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    return 0 if report["ready_for_review"] is True else 2


if __name__ == "__main__":
    raise SystemExit(run())
