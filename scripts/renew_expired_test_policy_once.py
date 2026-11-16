"""One owner-approved two-hour renewal, bounded to this maintenance window.

Uses keys already held by the private test setup service. Never provisions a
policy or grants access; rejects paused/revoked/unconsented or foreign bindings.
No automatic retries after an uncertain commit. No HTTP or Google calls.
"""
import base64
from datetime import datetime, timezone
import json
import os
import sys

from private_apply_test_read_policy import APPROVED_TEST_BINDING, EnvelopeCipher, _digest

WINDOW_END = datetime(2026, 11, 13, 23, 0, tzinfo=timezone.utc)
EXPECTED_ADMIN = "nexus_inbox_teste"
EXPECTED_DATABASE = "nexus_whatsapp_inbox_teste"


def renew(connect, cipher, index_key):
    binding = APPROVED_TEST_BINDING
    locator = _digest(index_key, "calendar-read-policy-binding", list(binding))
    con = None
    commit_started = False
    stage = "connection"
    try:
        con = connect()
        if con.autocommit is not False:
            raise ValueError()
        cur = con.cursor()
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL idle_in_transaction_session_timeout='15s'")
        cur.execute("SELECT current_database()=%s,current_user=%s,clock_timestamp()<%s",
                    (EXPECTED_DATABASE, EXPECTED_ADMIN, WINDOW_END))
        if cur.fetchone() != (True, True, True):
            raise ValueError()
        stage = "binding_and_flags"
        cur.execute("SELECT revision,read_authorized,clinic_consented,paused,revoked,"
                    "valid_until<=clock_timestamp(),key_id,nonce,ciphertext "
                    "FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s FOR UPDATE",
                    (locator,))
        row = cur.fetchone()
        if row is None or len(row) != 9 or row[1:6] != (True, True, False, False, True):
            raise ValueError()
        expected = dict(operator_id=binding[0], clinic_id=binding[1], calendar_id=binding[2],
                        google_account=binding[3], professional_id="profissional-piloto",
                        unit_id="unidade-piloto", calendar_timezone="America/Sao_Paulo")
        if json.loads(cipher.open("calendar-read-policy", locator, row[6:9])) != expected:
            raise ValueError()
        stage = "update_expiry"
        cur.execute("UPDATE nexus_calendar_policy_v1.policies "
                    "SET valid_until=clock_timestamp()+interval '2 hours' "
                    "WHERE binding_hash=%s AND revision=%s AND read_authorized IS TRUE "
                    "AND clinic_consented IS TRUE AND paused IS FALSE AND revoked IS FALSE "
                    "AND valid_until<=clock_timestamp() AND clock_timestamp()<%s "
                    "RETURNING revision,valid_until,clock_timestamp()",
                    (locator, row[0], WINDOW_END))
        updated = cur.fetchone()
        if (updated is None or len(updated) != 3 or type(updated[0]) is not int
                or updated[0] <= row[0] or not 7190 <= (updated[1]-updated[2]).total_seconds() <= 7200):
            raise ValueError()
        stage = "commit"
        commit_started = True
        con.commit()
        cur.close()
        con.close()
        con = None
        stage = "independent_readback"
        with connect() as check:
            with check.cursor() as verify:
                verify.execute("SET TRANSACTION READ ONLY")
                verify.execute("SET LOCAL statement_timeout='5s'")
                verify.execute("SELECT revision,valid_until,read_authorized,clinic_consented,paused,revoked "
                               "FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s", (locator,))
                confirmed = verify.fetchone()
                if confirmed != (updated[0], updated[1], True, True, False, False):
                    raise ValueError()
                check.rollback()
        return {"outcome": "RENEWED_AND_READ_BACK", "binding_verified": True,
                "policy_flags_unchanged": True, "expires_at_utc": updated[1].isoformat(),
                "calendar_read_performed": False}
    except Exception:
        if con is not None:
            try: con.rollback()
            except Exception: pass
        return {"outcome": "UNKNOWN_RECONCILE_NO_RETRY" if commit_started else "REJECTED_NO_COMMIT",
                "stage": stage, "calendar_read_performed": False}
    finally:
        if con is not None:
            try: con.close()
            except Exception: pass


def main():
    if sys.argv[1:] != ["--owner-approved-two-hours-20261113"]:
        return 2
    try:
        import psycopg
        if datetime.now(timezone.utc) >= WINDOW_END:
            raise ValueError()
        dsn = os.environ.pop("PILOT_DATABASE_ADMIN_DSN")
        encryption = base64.b64decode(os.environ.pop("PILOT_BROWSER_ENCRYPTION_KEY_B64"), validate=True)
        index = base64.b64decode(os.environ.pop("PILOT_BROWSER_INDEX_KEY_B64"), validate=True)
        if len(encryption) != 32 or len(index) != 32:
            raise ValueError()
        class Provider:
            def active(self): return "render-v1", encryption
            def get(self, key_id):
                if key_id != "render-v1": raise ValueError()
                return encryption
        def connect():
            return psycopg.connect(dsn, sslmode="require", require_auth="scram-sha-256",
                                   connect_timeout=5, autocommit=False)
        result = renew(connect, EnvelopeCipher(Provider()), index)
    except Exception:
        result = {"outcome": "REJECTED_NO_COMMIT", "stage": "inputs", "calendar_read_performed": False}
    print("TEST_POLICY_RENEWAL " + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result["outcome"] == "RENEWED_AND_READ_BACK" else 1


if __name__ == "__main__": raise SystemExit(main())
