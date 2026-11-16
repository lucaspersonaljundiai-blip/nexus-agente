"""Explicit reviewed incremental V6 upgrade, private operator only."""
import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from .v6_private_schema_installer import approved_admin_dsn, _transaction_body


def main(environ=None):
    env = os.environ if environ is None else environ
    try:
        dsn = env.get('NEXUS_V6_MIGRATION_ADMIN_DSN', '')
        raw = (Path(__file__).resolve().parents[1] /
               'migrations/v6_booking_receipt_phase.sql').read_bytes()
        if (env.get('NEXUS_V6_PRIVATE_RECEIPT_UPGRADE') != 'YES'
                or not approved_admin_dsn(dsn)
                or env.get('NEXUS_V6_REVIEWED_RECEIPT_SQL_SHA256') !=
                    hashlib.sha256(raw).hexdigest()):
            raise PermissionError()
        import psycopg
        tls = parse_qs(urlsplit(dsn).query).get('sslmode', ['require'])[0]
        with psycopg.connect(dsn, autocommit=False,
                             connect_timeout=5, sslmode=tls) as conn:
            conn.execute("SET LOCAL lock_timeout='3s'")
            conn.execute("SET LOCAL statement_timeout='25s'")
            conn.execute(_transaction_body(raw.decode('utf-8')))
        print('V6_RECEIPT_PHASE_UPGRADED_NOT_STARTED')
        return 0
    except Exception:
        print('V6_RECEIPT_PHASE_UPGRADE_DENIED')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
