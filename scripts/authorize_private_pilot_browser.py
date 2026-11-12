"""Private, operator-authorized job for one browser identification window.

This command is invoked through an authenticated Render deployment. It calls
only authorize(), uses the existing five-minute single-use record and refuses
a second authorization. It never promotes a candidate or grants an admin.
"""
import argparse
import base64
import os
from pathlib import Path
import sys

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nexus_integrado"))
from nexus_adaptacao.google_operator_ceremony_admin import PrivateCeremonyOperator, AUTHORIZE
from nexus_adaptacao.google_operator_identification_pg import PostgresOperatorIdentificationStore
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pair-id", required=True)
    args = parser.parse_args()
    key = base64.b64decode(os.environ["PILOT_BROWSER_ENCRYPTION_KEY_B64"], validate=True)
    index = base64.b64decode(os.environ["PILOT_BROWSER_INDEX_KEY_B64"], validate=True)
    if len(key) != 32 or len(index) != 32 or key == index:
        raise ValueError()
    dsn = os.environ["PILOT_DATABASE_ADMIN_DSN"]

    class Keys:
        def active(self):
            return "render-v1", key

        def get(self, key_id):
            if key_id != "render-v1":
                raise ValueError()
            return key

    def connect():
        return psycopg.connect(dsn, sslmode="require", connect_timeout=5,
            autocommit=False,
            options="-c statement_timeout=5000 -c lock_timeout=2000")

    with connect() as connection:
        row = connection.execute(
            "SELECT current_database() = %s, current_user = %s",
            ("nexus_whatsapp_inbox_teste", "nexus_inbox_teste"),
        ).fetchone()
        if not all(row):
            raise ValueError()
        connection.rollback()
    store = PostgresOperatorIdentificationStore(
        connect, EnvelopeCipher(Keys()), index_key=index)
    operator = PrivateCeremonyOperator(administrative_store=store)
    record = operator.authorize(args.pair_id, confirmation=AUTHORIZE)
    print("PILOT_BROWSER authorized=True expires_at=" + record.expires_at.isoformat(), flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("PILOT_BROWSER authorization_failed_reconcile_privately", flush=True)
        sys.exit(1)
