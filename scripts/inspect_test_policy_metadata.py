"""One bounded read-only test DB inspection; HTTP exposes health only.

No OAuth, keys, encrypted fields, identities, grants or policy writes.
Results go only to the owner's Render logs. Not evidence of Calendar READ.
"""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

ROLE = "nexus_pilot_runtime_v1"
DATABASE = "nexus_whatsapp_inbox_teste"
TABLE = "nexus_calendar_policy_v1.policies"
COLUMNS = ("binding_hash", "revision", "valid_until", "read_authorized",
           "clinic_consented", "paused", "revoked", "key_id", "nonce", "ciphertext")


def inspect(connection):
    """Caller must already open a read-only transaction; always rolls back."""
    stage = "connection_guard"
    try:
        with connection.cursor() as cur:
            cur.execute("SHOW transaction_read_only")
            if cur.fetchone() != ("on",):
                raise ValueError()
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute("SET LOCAL lock_timeout='1s'")
            cur.execute("SELECT current_database()=%s, current_user=%s", (DATABASE, ROLE))
            if cur.fetchone() != (True, True):
                raise ValueError()
            stage = "schema_lookup"
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (TABLE,))
            exists = cur.fetchone()
            if exists == (False,):
                return {"status": "POLICY_TABLE_MISSING", "read_performed": False}
            if exists != (True,):
                raise ValueError()
            stage = "privilege_lookup"
            cur.execute("SELECT has_schema_privilege(current_user,%s,'USAGE')",
                        ("nexus_calendar_policy_v1",))
            if cur.fetchone() != (True,):
                return {"status": "POLICY_SCHEMA_USAGE_DENIED", "read_performed": False}
            for column in COLUMNS:
                cur.execute("SELECT has_column_privilege(current_user,%s,%s,'SELECT')",
                            (TABLE, column))
                if cur.fetchone() != (True,):
                    return {"status": "POLICY_SELECT_DENIED", "read_performed": False}
            stage = "aggregate_lookup"
            # All-row aggregate, NOT a claim about the operator's exact binding.
            # Never fetch binding_hash, ciphertext, identities or timestamps.
            cur.execute("SELECT count(*)>0, "
                        "count(*) FILTER (WHERE read_authorized IS TRUE AND clinic_consented IS TRUE "
                        "AND paused IS FALSE AND revoked IS FALSE AND valid_until>clock_timestamp())>0, "
                        "count(*)=1, "
                        "count(*) FILTER (WHERE read_authorized IS TRUE AND clinic_consented IS TRUE "
                        "AND paused IS FALSE AND revoked IS FALSE)>0, "
                        "count(*) FILTER (WHERE valid_until>clock_timestamp())>0, "
                        "count(*) FILTER (WHERE read_authorized IS NOT TRUE)>0, "
                        "count(*) FILTER (WHERE clinic_consented IS NOT TRUE)>0, "
                        "count(*) FILTER (WHERE paused IS NOT FALSE)>0, "
                        "count(*) FILTER (WHERE revoked IS NOT FALSE)>0 "
                        "FROM nexus_calendar_policy_v1.policies")
            row = cur.fetchone()
            if type(row) is not tuple or len(row) != 9 or any(type(x) is not bool for x in row):
                raise ValueError()
            stage = "latest_login_state"
            cur.execute("SELECT claimed_at IS NOT NULL,completed_at IS NOT NULL,"
                        "expires_at>clock_timestamp() FROM nexus_operator_v1.login_intents "
                        "WHERE expires_at>clock_timestamp()-interval '15 minutes' "
                        "ORDER BY expires_at DESC LIMIT 1")
            login = cur.fetchone()
            if login is not None and (type(login) is not tuple or len(login) != 3
                                      or any(type(x) is not bool for x in login)):
                raise ValueError()
            stage = "login_acl"
            cur.execute("SELECT has_any_column_privilege(current_user,'nexus_operator_v1.principals','UPDATE'),"
                        "has_any_column_privilege(current_user,'nexus_operator_v1.login_intents','UPDATE'),"
                        "has_any_column_privilege(current_user,'nexus_operator_v1.sessions','INSERT'),"
                        "has_any_column_privilege(current_user,'nexus_operator_v1.sessions','UPDATE')")
            acl = cur.fetchone()
            if type(acl) is not tuple or len(acl) != 4 or any(type(x) is not bool for x in acl):
                raise ValueError()
            stage = "calendar_enrollment_state"
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_oauth_v1.tokens),"
                        "EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks)")
            enrollment = cur.fetchone()
            if type(enrollment) is not tuple or len(enrollment) != 2 or any(type(x) is not bool for x in enrollment):
                raise ValueError()
            stage = "operator_session_state"
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_operator_v1.sessions),"
                        "EXISTS(SELECT 1 FROM nexus_operator_v1.sessions "
                        "WHERE revoked IS FALSE AND expires_at>clock_timestamp())")
            sessions = cur.fetchone()
            if type(sessions) is not tuple or len(sessions) != 2 or any(type(x) is not bool for x in sessions):
                raise ValueError()
            stage = "v6_catalog_only"
            # This is PostgreSQL metadata only. Never read V6 tables, any
            # patient row, credentials, policies or authorization grants.
            # The exact read-only database/session identity was checked above.
            cur.execute("""SELECT 
                to_regnamespace('nexus_v6_test') IS NOT NULL,
                EXISTS(SELECT 1 FROM pg_catalog.pg_roles
                       WHERE rolname='nexus_v6_runtime'),
                EXISTS(SELECT 1 FROM pg_catalog.pg_roles
                       WHERE rolname='nexus_v6_runtime'
                         AND rolcanlogin IS TRUE),
                (SELECT count(*) FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='nexus_v6_test' AND c.relkind='r')""")
            v6 = cur.fetchone()
            if (type(v6) is not tuple or len(v6) != 4
                    or any(type(x) is not bool for x in v6[:3])
                    or type(v6[3]) is not int or not 0 <= v6[3] <= 1000):
                raise ValueError()
            return {"status": "POLICY_METADATA_READ", "any_policy": row[0],
                    "any_current_enabled_policy": row[1],
                    "single_policy": row[2], "any_enabled_flags": row[3],
                    "any_unexpired_policy": row[4], "any_unauthorized_policy": row[5],
                    "any_unconsented_policy": row[6], "any_paused_policy": row[7],
                    "any_revoked_policy": row[8],
                    "recent_login_intent_found": login is not None,
                    "latest_login_claimed": login[0] if login is not None else None,
                    "latest_login_completed": login[1] if login is not None else None,
                    "latest_login_unexpired": login[2] if login is not None else None,
                    "principal_row_lock_privilege": acl[0], "intent_update_privilege": acl[1],
                    "session_insert_privilege": acl[2], "session_update_privilege": acl[3],
                    "calendar_credential_present": enrollment[0],
                    "calendar_enrollment_lock_present": enrollment[1],
                    "operator_session_present": sessions[0],
                    "any_unexpired_operator_session": sessions[1],
                    # Catalog presence is not authenticated V6 access,
                    # schema readiness or permission to start a pilot.
                    "v6_schema_present": v6[0],
                    "v6_runtime_role_present": v6[1],
                    "v6_runtime_login_enabled": v6[2],
                    "v6_physical_table_count": v6[3],
                    "v6_runtime_authentication_verified": False,
                    "v6_ready_for_booking": False,
                    "binding_verified": False, "decryption_verified": False,
                    "read_performed": False}
    except Exception:
        return {"status": "NOT_VERIFIED", "stage": stage, "read_performed": False}
    finally:
        connection.rollback()


def run_once():
    host = os.environ.pop("POLICY_DIAG_HOST", "")
    password = os.environ.pop("POLICY_DIAG_PASSWORD", "")
    try:
        import psycopg
        if not host or not password:
            raise ValueError()
        with psycopg.connect(host=host, port=5432, user=ROLE, password=password,
                              dbname=DATABASE, sslmode="require",
                              require_auth="scram-sha-256", connect_timeout=5,
                              options="-c default_transaction_read_only=on "
                                      "-c statement_timeout=5000 -c lock_timeout=1000 "
                                      "-c idle_in_transaction_session_timeout=10000",
                              autocommit=False) as connection:
            return inspect(connection)
    except Exception:
        return {"status": "CONNECTION_NOT_VERIFIED", "read_performed": False}


class HealthOnly(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path == "/healthz"
        self.send_response(200 if ok else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b'{"alive":true}' if ok else b'{"error":"not_found"}')

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    print("POLICY_METADATA_DIAGNOSTIC " + json.dumps(run_once(), sort_keys=True), flush=True)
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), HealthOnly).serve_forever()
