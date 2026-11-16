"""One-shot V6 TEST schema installer. PRIVATE operator only, no HTTP endpoints.

A reviewed migration and grants template are installed atomically in the
already existing Render TEST database. No role creation, secret emission,
patient access, Google/Meta calls, V5 mutation, or automatic installation.
The production entrypoint remains the fail-closed standby WSGI.
"""
import hashlib
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

_TEST_HOST = "dpg-dbqggalbedkc73dhkn30-a"
_TEST_DB = "nexus_whatsapp_inbox_teste"
_TEST_OWNER = "nexus_inbox_teste"
_RUNTIME_ROLE = "nexus_v6_runtime"
_SCHEMA = "nexus_v6_test"
_ROOT = Path(__file__).resolve().parents[1]


class V6InstallDenied(PermissionError):
    """No SQL error, database metadata or credential may leave this boundary."""


def approved_admin_dsn(dsn):
    if (type(dsn) is not str or not 20 <= len(dsn) <= 8192
            or any(ord(c) < 33 or ord(c) == 127 for c in dsn)):
        return False
    try:
        u = urlsplit(dsn)
        q = parse_qs(u.query, strict_parsing=True)
        return (u.scheme in ("postgres", "postgresql")
                and u.hostname in (_TEST_HOST, _TEST_HOST + ".internal")
                and u.port in (None, 5432)
                and unquote(u.username or "") == _TEST_OWNER
                and bool(u.password)
                and unquote(u.path) == "/" + _TEST_DB
                and not u.fragment
                and set(q) <= {"sslmode"}
                and q.get("sslmode", ["require"]) in (
                    ["require"], ["verify-ca"], ["verify-full"]))
    except (ValueError, TypeError):
        return False


def reviewed_sql_files():
    schema = (_ROOT / "migrations/v6_independent_test_schema.sql").read_bytes()
    grants = (_ROOT / "migrations/v6_runtime_grants_template.sql").read_bytes()
    return schema, grants


def approved_manifest_digest(schema, grants):
    return hashlib.sha256(schema + b"\x00" + grants).hexdigest()


def _transaction_body(text):
    """Accept only reviewed SQL files with exactly one BEGIN and one COMMIT."""
    if type(text) is not str:
        raise V6InstallDenied("V6_SCHEMA_DENIED")
    lines = text.splitlines()
    starts = [i for i, s in enumerate(lines) if s.strip() == "BEGIN;"]
    ends = [i for i, s in enumerate(lines) if s.strip() == "COMMIT;"]
    if (len(starts) != 1 or len(ends) != 1
            or starts[0] >= ends[0]
            or any(line.strip() and not line.lstrip().startswith("--")
                   for line in lines[ends[0]+1:])):
        raise V6InstallDenied("V6_SCHEMA_DENIED")
    return "\n".join(lines[starts[0]+1:ends[0]])


def install_atomically(connect, *, expected_database, expected_owner,
                       schema, grants):
    """Core installer; only caller with trusted private guard may invoke it.

    CI separately calls this using an ephemeral Postgres instance, NEVER
    production. All SQL statements, including grants, share one transaction.
    Database and session_user are verified before any DDL. A preexisting
    V6 schema is NEVER modified by this first-install command.
    """
    if (not callable(connect)
            or type(expected_database) is not str
            or type(expected_owner) is not str
            or _RUNTIME_ROLE != "nexus_v6_runtime"):
        raise V6InstallDenied("V6_SCHEMA_DENIED")
    schema_sql = _transaction_body(schema)
    grants_sql = _transaction_body(grants)
    if (grants_sql.count(':"v6_app_role"') != 4
            or "ALTER DEFAULT PRIVILEGES" in grants_sql.upper()
            or "ON ALL TABLES" in grants_sql.upper()
            or "CREATE ROLE" in grants_sql.upper()
            or "DROP " in grants_sql.upper()):
        raise V6InstallDenied("V6_SCHEMA_DENIED")
    grants_sql = grants_sql.replace(':"v6_app_role"', '"nexus_v6_runtime"')
    try:
        conn = connect()
        if getattr(conn, "autocommit", None) is not False:
            try: conn.close()
            finally: raise V6InstallDenied("V6_SCHEMA_DENIED")
        with conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ WRITE")
                cur.execute("SET LOCAL lock_timeout='3s'")
                cur.execute("SET LOCAL statement_timeout='25s'")
                cur.execute("SELECT current_database(), session_user")
                if cur.fetchone() != (expected_database, expected_owner):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                cur.execute("SELECT to_regnamespace('nexus_v6_test') IS NULL")
                if cur.fetchone() != (True,):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                cur.execute("""SELECT rolcanlogin,rolsuper,rolcreatedb,
                               rolcreaterole,rolreplication,rolbypassrls
                               FROM pg_roles WHERE rolname='nexus_v6_runtime'""")
                role = cur.fetchone()
                # The private readiness probe must log in as this
                # dedicated role. A NOLOGIN role can pass SET ROLE tests
                # but cannot authenticate from the V6 private runner.
                if (role is None or role[0] is not True
                        or any(x is True for x in role[1:])):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                # A runtime that inherits ownership/admin rights is not
                # a least-privileged role, even if explicit grants look safe.
                cur.execute("""SELECT pg_has_role(
                         'nexus_v6_runtime', %s, 'USAGE')""",
                            (expected_owner,))
                if cur.fetchone() != (False,):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                # A preexisting LOGIN role might obtain elevated privileges
                # from ANY other membership, including SET ROLE when NOINHERIT
                # prevents automatic inheritance. The dedicated V6 runtime
                # must have no group memberships before the first install.
                cur.execute("""SELECT EXISTS (
                    SELECT 1 FROM pg_auth_members m
                    JOIN pg_roles runtime ON runtime.oid=m.member
                    WHERE runtime.rolname='nexus_v6_runtime'
                )""")
                if cur.fetchone() != (False,):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                # Global DEFAULT grants affect all future schemas; reject
                # accidental grants before creating ANY relation.
                cur.execute("""SELECT EXISTS (
                  SELECT 1 FROM pg_default_acl d
                  CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                  WHERE d.defaclnamespace=0 AND d.defaclobjtype='r'
                  AND (a.grantee=0 OR a.grantee=(
                      SELECT oid FROM pg_roles
                      WHERE rolname='nexus_v6_runtime'))
                )""")
                if cur.fetchone() != (False,):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                cur.execute(schema_sql)
                cur.execute(grants_sql)
                cur.execute("""SELECT count(*) FROM pg_class c
                       JOIN pg_namespace n ON n.oid=c.relnamespace
                       WHERE n.nspname='nexus_v6_test' AND c.relkind='r'""")
                if cur.fetchone() != (5,):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
                cur.execute("""SELECT
                  has_table_privilege('nexus_v6_runtime',
                      'nexus_v6_test.runs', 'SELECT'),
                  has_table_privilege('nexus_v6_runtime',
                      'nexus_v6_test.runs', 'UPDATE'),
                  has_table_privilege('nexus_v6_runtime',
                      'nexus_v6_test.bookings', 'INSERT'),
                  has_table_privilege('nexus_v6_runtime',
                      'nexus_v6_test.offers', 'DELETE')""")
                if cur.fetchone() != (True, False, True, False):
                    raise V6InstallDenied("V6_SCHEMA_DENIED")
        return True
    except Exception as exc:
        raise V6InstallDenied("V6_SCHEMA_DENIED") from None


def main(environ=None):
    """Private, explicit operator command; no URL, token, SQL in stdout."""
    env = os.environ if environ is None else environ
    try:
        dsn = env.get("NEXUS_V6_MIGRATION_ADMIN_DSN", "")
        if (env.get("NEXUS_V6_PRIVATE_SCHEMA_INSTALL") != "YES"
                or not approved_admin_dsn(dsn)):
            raise V6InstallDenied("V6_SCHEMA_DENIED")
        schema, grants = reviewed_sql_files()
        reviewed = env.get("NEXUS_V6_REVIEWED_SQL_SHA256", "")
        if (len(reviewed) != 64
                or reviewed != approved_manifest_digest(schema, grants)):
            raise V6InstallDenied("V6_SCHEMA_DENIED")
        import psycopg
        tls = parse_qs(urlsplit(dsn).query).get("sslmode", ["require"])[0]
        ok = install_atomically(
            lambda: psycopg.connect(
                dsn, autocommit=False, connect_timeout=5, sslmode=tls),
            expected_database=_TEST_DB, expected_owner=_TEST_OWNER,
            schema=schema.decode("utf-8"),
            grants=grants.decode("utf-8"))
        if ok is True:
            print("V6_PRIVATE_TEST_SCHEMA_INSTALLED_NOT_OPERATIONAL")
            return 0
    except Exception:
        pass
    print("V6_PRIVATE_SCHEMA_DENIED")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
