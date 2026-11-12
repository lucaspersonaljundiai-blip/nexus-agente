"""Activate only the authorized fresh pilot role from an isolated private build."""
import base64
import hashlib
import hmac
import os
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROLE = "nexus_pilot_runtime_v1"
DATABASE = "nexus_whatsapp_inbox_teste"


def scram_verifier(password):
    salt = os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, 4096)
    stored = hashlib.sha256(hmac.new(salted, b"Client Key", hashlib.sha256).digest()).digest()
    server = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    encode = lambda value: base64.b64encode(value).decode("ascii")
    return "SCRAM-SHA-256$4096:" + encode(salt) + "$" + encode(stored) + ":" + encode(server)


def main():
    password = os.environ["PILOT_LOGIN_PASSWORD"]
    if len(password) < 32 or not password.isascii():
        raise ValueError()
    admin_dsn = os.environ["PILOT_DATABASE_ADMIN_DSN"]
    with psycopg.connect(admin_dsn, sslmode="require", connect_timeout=5,
                         options="-c statement_timeout=10000 -c lock_timeout=5000") as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(703198121)")
            cursor.execute("SELECT current_database()")
            if cursor.fetchone()[0] != DATABASE:
                raise ValueError()
            cursor.execute("""SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                rolinherit, rolreplication, rolbypassrls FROM pg_roles WHERE rolname=%s""", (ROLE,))
            row = cursor.fetchone()
            if row is None or any(row[1:]):
                raise ValueError()
            cursor.execute("""SELECT count(*) FROM pg_auth_members m JOIN pg_roles r
                ON r.oid=m.member WHERE r.rolname=%s""", (ROLE,))
            if cursor.fetchone()[0]:
                raise ValueError()
            cursor.execute("""SELECT count(*) FROM pg_tables WHERE schemaname IN
                ('nexus_operator_v1','nexus_identification_v1','nexus_oauth_v1')""")
            if cursor.fetchone()[0] != 14:
                raise ValueError()
            if not row[0]:
                verifier = scram_verifier(password)
                cursor.execute(sql.SQL("ALTER ROLE {} PASSWORD {} LOGIN").format(
                    sql.Identifier(ROLE), sql.Literal(verifier)))
    config = conninfo_to_dict(admin_dsn)
    config.update(user=ROLE, password=password, dbname=DATABASE, sslmode="require",
                  require_auth="scram-sha-256", connect_timeout="5")
    with psycopg.connect(**config) as scoped:
        with scoped.cursor() as cursor:
            cursor.execute("""SELECT current_user=%s, current_database()=%s,
                has_schema_privilege(current_user,'nexus_operator_v1','USAGE'),
                NOT has_schema_privilege(current_user,'public','CREATE')""", (ROLE, DATABASE))
            if not all(cursor.fetchone()):
                raise ValueError()
        scoped.rollback()
    print("PILOT_ROLE activated=True scram_connection=True", flush=True)
    import urllib.request
    import urllib.error
    try:
        with urllib.request.urlopen(
            "https://nexus-agenda-login-teste.onrender.com/operator/enroll",
            timeout=20,
        ) as response:
            page = response.read(65536)
            ready = response.status == 200 and b'id="identify"' in page and b'id="login"' in page
        print("PILOT_PAGE identification_buttons=%s" % ready, flush=True)
        if not ready:
            return 1
    except (urllib.error.URLError, TimeoutError):
        print("PILOT_PAGE unavailable", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, psycopg.Error):
        print("PILOT_ROLE activation_or_verification_failed", flush=True)
        sys.exit(1)
