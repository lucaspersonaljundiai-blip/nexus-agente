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
            and bool(env["NEXUS_V6_PRIVATE_DATABASE_URL"])):
        try:
            if connect_factory is None:
                import psycopg
                dsn = env["NEXUS_V6_PRIVATE_DATABASE_URL"]

                def connect_factory():
                    return psycopg.connect(
                        dsn, autocommit=False, connect_timeout=5)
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
