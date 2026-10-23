"""Run the unchanged Skynet v2 PostgreSQL tests over isolated loopback TCP.

This is a review harness, not a service entrypoint. Requires the exact reviewed
external package, a disposable PG16 cluster and explicit opt-in. No schema or
server is created here. The upstream fixture resets its dedicated schema and
restarts its dedicated server. Never point this runner at an existing database.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import unittest


def configure():
    if os.environ.get("NEXUS_OAUTH_LOOPBACK_REVIEW") != "local-synthetic-only":
        raise RuntimeError("Explicit synthetic-only review opt-in required")
    if os.geteuid() == 0:
        raise RuntimeError("Run as the disposable cluster's non-root OS owner")
    package = Path(os.environ["NEXUS_OAUTH_REVIEW_PACKAGE"]).resolve()
    root = Path(os.environ["NEXUS_PG_TEST_ROOT"]).resolve()
    if root.name != "pg-local-lab" or (root / "LOCAL_SYNTHETIC_ONLY").read_text().strip() != "nexus-oauth-local-lab-v1":
        raise RuntimeError("Dedicated disposable cluster marker required")
    if (root / "LOOPBACK_REVIEW_ONLY").read_text().strip() != "morpheus-loopback-review-v1":
        raise RuntimeError("Dedicated loopback review marker required")
    expected = {
        "nexus_adaptacao/google_oauth_backend_http.py": "a66c89da63426144172c51787985bf1dce2aa178e19e037c913a0037d51fa019",
        "nexus_adaptacao/google_oauth_pg_storage.py": "fc0b5fb2c272651b4ae43335b9c12440ac0c2738c28fe8c4d1b76667b9a93f86",
        "nexus_adaptacao/google_oauth_readonly_preflight.py": "a658c7fb50ffddefc414e38eed3010c3137724df5d92b7a5f57ac6d00384c877",
        "tests/test_google_oauth_backend_http.py": "6c1c7ec3de080c6239874f7d40556c0e4166a7dcccc52538b7c5f4ccea302208",
        "tests/test_google_oauth_pg_storage.py": "b7301308c652b7fe04a4b21d96f7ba6b4c526ac103692e7f04114eb24143b825",
        "tests/test_google_oauth_pg_preflight.py": "bc5ae0a34171b90fe88f2d11b7417b8257c7ddc8e96953cd518dce1b2a4ac419",
        "tests/test_google_oauth_pg_real.py": "8f145497f4922d9971d34abe5e6d96f02ab2f6c9ee97cbb55e9fdc7b1223953a",
    }
    for path, digest in expected.items():
        if hashlib.sha256((package / "nexus_integrado" / path).read_bytes()).hexdigest() != digest:
            raise RuntimeError("Reviewed package hash mismatch")
    # The OAuth dependencies below are absent from deployed d74c1ca. Obtain
    # exact bytes from upstream 1dbc49c, never silently import another checkout.
    dependencies = {
        "nexus_adaptacao/__init__.py": "3c869d387c84b861ea65e6f2ca1afeeb1b397f91",
        "nexus_adaptacao/rules.py": "517c1a2921036c4b7bed60f30927a4eb2216e97e",
        "nexus_adaptacao/google_oauth_callback_offline.py": "e87f8eb35cefe53b8222ae284da0dd221a27cafa",
        "nexus_adaptacao/google_oauth_official_exchange.py": "7d17f779d6c8ec65961e4ff2418af08c3b2fe1f7",
    }
    for path, digest in dependencies.items():
        data = (package / "nexus_integrado" / path).read_bytes()
        if hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != digest:
            raise RuntimeError("Reviewed upstream dependency hash mismatch")
    sys.path[:0] = [str(package / "nexus_integrado"), str(package / "nexus_integrado/tests")]
    os.environ["NEXUS_PG_REAL_TESTS"] = "local-synthetic-only"
    import test_google_oauth_pg_real as real
    real.connect = loopback_connect
    real.storage = loopback_storage
    # Only the transport assertion changes; every behavioral test is unchanged.
    real.RealPostgresTests.test_01_server_is_local_only_and_role_least_privilege = check_local_role
    return real


def loopback_connect(admin=False):
    import getpass
    import psycopg
    import test_google_oauth_pg_real as real
    real.lab_root()
    return psycopg.connect(host="127.0.0.1", port=55439, dbname=real.DBNAME,
        user=getpass.getuser() if admin else real.APP, connect_timeout=5,
        options="-c statement_timeout=5000 -c lock_timeout=3000",
        application_name="morpheus_synthetic_oauth_review", autocommit=False)


def loopback_storage(factory=loopback_connect):
    import test_google_oauth_pg_real as real
    return real.PostgresOAuthStorage(factory, real.EnvelopeCipher(real.FixtureKeys()),
        clock=lambda:real.fixtures.NOW, index_key=b"i"*32)


def check_cluster(self):
    import test_google_oauth_pg_real as real
    with loopback_connect(admin=True) as db:
        self.assertEqual("127.0.0.1", db.execute("SHOW listen_addresses").fetchone()[0])
        self.assertEqual("", db.execute("SHOW unix_socket_directories").fetchone()[0])
        self.assertTrue(db.execute("SHOW server_version").fetchone()[0].startswith("16."))
        self.assertEqual(real.lab_root()/"data", Path(db.execute("SHOW data_directory").fetchone()[0]).resolve())
        self.assertEqual((False,)*5, db.execute("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s", (real.APP,)).fetchone())
        self.assertEqual("on", db.execute("SHOW fsync").fetchone()[0])
        self.assertEqual("on", db.execute("SHOW synchronous_commit").fetchone()[0])
        self.assertEqual("on", db.execute("SHOW full_page_writes").fetchone()[0])


def check_local_role(self):
    import test_google_oauth_pg_real as real
    check_cluster(self)
    with loopback_connect() as db:
        self.assertEqual(real.APP,db.execute("SELECT current_user").fetchone()[0])
        self.assertFalse(db.execute("SELECT has_schema_privilege(current_user,'nexus_oauth_v1','CREATE')").fetchone()[0])


# Spawned workers re-import this module, installing the same adapter before
# the upstream race_worker executes. No original package file is modified.
real_tests = configure()

if __name__ == "__main__":
    # Validate target identity BEFORE upstream setUp can reset any schema.
    check_cluster(unittest.TestCase())
    try:
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(real_tests.RealPostgresTests))
    finally:
        root = real_tests.lab_root()
        ctl = [str(root/"install/bin/pg_ctl"), "-D", str(root/"data")]
        subprocess.run(ctl + ["stop", "-m", "fast", "-w"], capture_output=True)
        if subprocess.run(ctl + ["status"], capture_output=True).returncode != 3:
            raise RuntimeError("Disposable cluster shutdown not confirmed")
    sys.exit(not result.wasSuccessful())
