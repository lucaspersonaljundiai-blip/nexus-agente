"""Offline safety checks with synthetic configuration; no credentials or DB."""
import base64
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "local_pilot_preflight.py"
_SPEC = importlib.util.spec_from_file_location("pilot_preflight_test_module", _SCRIPT)
p = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(p)


def runtime():
    return {"system": "Linux", "python_version": (3, 12, 1),
            "packages": dict(p.PINNED_VERSIONS), "libpq_version": 180000,
            "require_auth_supported": True}


DSN = "postgresql://nexus_pilot_runtime_v1:synthetic@127.0.0.1/pilot?sslmode=require&require_auth=scram-sha-256"


def google_environment():
    return {"NEXUS_OPERATOR_SUPERVISOR_ENABLED": "1", "NEXUS_GOOGLE_OAUTH_ENABLED": "1",
            "NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID": "fixture-service",
            "NEXUS_GOOGLE_CLIENT_ID": "fixture.apps.googleusercontent.com",
            "NEXUS_GOOGLE_CLIENT_SECRET": "synthetic-client-secret",
            "NEXUS_GOOGLE_ORIGIN": "https://fixture.invalid",
            "NEXUS_GOOGLE_BINDINGS_JSON": json.dumps([["operator", "clinic", "calendar", "subject"]]),
            "NEXUS_GOOGLE_ENCRYPTION_KEY_B64": base64.b64encode(b"k" * 32).decode(),
            "NEXUS_GOOGLE_INDEX_KEY_B64": base64.b64encode(b"i" * 32).decode(),
            p.RUNTIME_DSN: DSN}


def write_mapping():
    return dict(operator_id="operator", clinic_id="clinic", calendar_id="calendar",
                google_account="subject", professional_id="professional", unit_id="unit",
                enrollment_reference="fixture-private-reference")


class EnvironmentTests(unittest.TestCase):
    def test_separate_calendar_consent_requires_exact_local_settings(self):
        env = {key:value for key,value in google_environment().items()
               if key in p.GOOGLE_REQUIRED or key == "NEXUS_GOOGLE_OAUTH_ENABLED"}
        env["NEXUS_GOOGLE_ORIGIN"] = "https://localhost"
        options = dict(calendar_consent=True, localhost_tls=True, runtime=runtime())
        self.assertTrue(p.check_environment(env, **options)["ok"])
        env.update(NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED="1",
                   NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON=json.dumps([write_mapping()]))
        self.assertTrue(p.check_environment(env, **options)["ok"])
        self.assertFalse(p.check_environment(env, **(options | {"localhost_tls":False}))["ok"])
        for unsafe in ({"NEXUS_OPERATOR_SUPERVISOR_ENABLED":"1"}, {"NEXUS_META_PROBE_ENABLED":"0"},
                       {"NEXUS_GOOGLE_ENROLLMENT_ENABLED":"1"}, {"NEXUS_GOOGLE_ORIGIN":"https://remote.invalid"},
                       {"NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON":"[]"},
                       {p.RUNTIME_DSN:DSN.replace("127.0.0.1","remote.invalid")}):
            self.assertFalse(p.check_environment(env | unsafe, **options)["ok"])

    def test_first_enrollment_requires_separate_local_tls_and_minimal_custody(self):
        env = {k: v for k, v in google_environment().items() if k in p.FIRST_ENROLLMENT_SETTINGS}
        env.update(NEXUS_GOOGLE_ORIGIN="https://localhost", NEXUS_GOOGLE_ENROLLMENT_ENABLED="1")
        options = dict(first_enrollment=True, localhost_tls=True, runtime=runtime())
        self.assertTrue(p.check_environment(env, **options)["ok"])
        self.assertFalse(p.check_environment(env, localhost_tls=True, runtime=runtime())["ok"])
        self.assertFalse(p.check_environment(env, **(options | {"localhost_tls": False}))["ok"])
        for name in p.FIRST_ENROLLMENT_SETTINGS:
            with self.subTest(missing=name):
                result = p.check_environment({k: v for k, v in env.items() if k != name}, **options)
                self.assertFalse(result["ok"])
                self.assertIn(name, result["missing_settings"])
        for updates in ({"NEXUS_GOOGLE_ENROLLMENT_ENABLED": "0"}, {"NEXUS_META_ACCESS_TOKEN": "unused"},
                        {"NEXUS_META_PROBE_ENABLED": "1"}, {"NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED": "1"},
                        {"NEXUS_OPERATOR_SUPERVISOR_ENABLED": "1"}, {"NEXUS_GOOGLE_OAUTH_ENABLED": "1"},
                        {p.RUNTIME_DSN: DSN.replace("127.0.0.1", "external.invalid")}):
            with self.subTest(setting=next(iter(updates))):
                self.assertFalse(p.check_environment(env | updates, **options)["ok"])

    def check(self, env):
        return p.check_environment(env, runtime=runtime())

    def test_disabled_is_valid_infrastructure_only(self):
        result = self.check({"NEXUS_OPERATOR_SUPERVISOR_ENABLED": "0"})
        self.assertTrue(result["ok"])
        self.assertFalse(result["supervisor_enabled"])
        self.assertFalse(result["operational_readiness_proven"])
        self.assertFalse(result["network_attempted"])
        self.assertFalse(result["database_attempted"])

    def test_localhost_origin_requires_direct_tls_profile_and_canonical_spelling(self):
        setting = "NEXUS_GOOGLE_ORIGIN"
        env = google_environment()
        exact = env | {setting: "https://localhost"}
        self.assertFalse(self.check(exact)["ok"])
        self.assertTrue(p.check_environment(exact, runtime=runtime(), localhost_tls=True)["ok"])
        for origin in ("", env[setting], "http://localhost", "https://localhost/",
                       "https://localhost:443", "https://localhost:8765", "https://127.0.0.1",
                       "https://localhost.evil.test", "https://user@localhost", "https://LOCALHOST",
                       "https://localhost.", "https://localhost?x", "https://localhost#x"):
            with self.subTest(origin=origin):
                self.assertFalse(p.check_environment({setting: origin}, runtime=runtime(),
                                                     localhost_tls=True)["ok"])

    def test_normal_supervisor_and_write_enrollment_are_not_admin_bootstrap(self):
        env = google_environment()
        env["NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED"] = "1"
        missing = self.check(env)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["missing_settings"], [p.WRITE_ENROLLMENTS])
        env[p.WRITE_ENROLLMENTS] = json.dumps([write_mapping()])
        self.assertTrue(self.check(env)["ok"])
        for flag in ("NEXUS_OPERATOR_SUPERVISOR_ENABLED", "NEXUS_GOOGLE_OAUTH_ENABLED"):
            with self.subTest(flag=flag):
                result = self.check(env | {flag: "0"})
                self.assertFalse(result["ok"])
                self.assertFalse(result["checks"]["write_requires_supervisor_and_oauth"])

    def test_write_mapping_must_match_read_binding_and_be_unique(self):
        row = write_mapping()
        other = row | {"operator_id": "other", "enrollment_reference": "other-reference"}
        env = google_environment() | {"NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED": "1",
            "NEXUS_GOOGLE_BINDINGS_JSON": json.dumps([["operator", "clinic", "calendar", "subject"],
                                                       ["other", "clinic", "calendar", "subject"]])}
        for rows in ([row], [row, other]):
            self.assertTrue(self.check(env | {p.WRITE_ENROLLMENTS: json.dumps(rows)})["ok"])
        invalid = ([], [row | {"calendar_id": "foreign"}],
                   [row, row | {"enrollment_reference": "duplicate-binding"}],
                   [row, other | {"enrollment_reference": row["enrollment_reference"]}],
                   [row | {"professional_id": "contains space"}], [row | {"unit_id": "x" * 251}],
                   [row | {"extra": "unknown"}], [{k:v for k,v in row.items() if k != "unit_id"}])
        for index, rows in enumerate(invalid):
            with self.subTest(index=index):
                result = self.check(env | {p.WRITE_ENROLLMENTS: json.dumps(rows)})
                self.assertFalse(result["ok"])
                self.assertFalse(result["checks"]["write_enrollment_bindings"])
                self.assertNotIn(row["enrollment_reference"], json.dumps(result))
        disabled = env | {"NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED": "0",
                          p.WRITE_ENROLLMENTS: "inactive-placeholder"}
        self.assertTrue(self.check(disabled)["ok"])

    def test_missing_known_fields_without_values(self):
        result = self.check({"NEXUS_OPERATOR_SUPERVISOR_ENABLED": "1"})
        self.assertFalse(result["ok"])
        self.assertIn(p.RUNTIME_DSN, result["missing_settings"])
        self.assertFalse(result["checks"]["supervisor_requires_oauth"])

    def test_remote_or_administrative_connections_and_overrides_rejected(self):
        invalid = [
            DSN.replace("postgresql://", "POSTGRESQL://"),
            DSN.replace("127.0.0.1", "db.remote.invalid"),
            DSN.replace("nexus_pilot_runtime_v1", "postgres"),
            DSN.replace("nexus_pilot_runtime_v1", "nexus_google_runtime_v1"),
            DSN.replace("?sslmode=require&require_auth=scram-sha-256", ""),
            DSN.replace("sslmode=require&require_auth=scram-sha-256", "sslmode=prefer"),
            DSN + "&user=postgres", DSN + "&host=db.remote.invalid",
            DSN + "&hostaddr=198.51.100.3", DSN + "&sslmode=disable",
            DSN + "&require_auth=none", DSN + "&service=remote",
            DSN.replace("127.0.0.1", "127.0.0.1,db.remote.invalid"),
            "host=127.0.0.1 user=nexus_pilot_runtime_v1 sslmode=require&require_auth=scram-sha-256",
        ]
        for dsn in invalid:
            with self.subTest(dsn=invalid.index(dsn)):
                self.assertFalse(self.check({p.RUNTIME_DSN: dsn})["ok"])
        for host in ("localhost", "127.0.0.1", "[::1]"):
            with self.subTest(host=host):
                self.assertTrue(self.check({p.RUNTIME_DSN: DSN.replace("127.0.0.1", host)})["ok"])

    def test_scram_must_be_explicit(self):
        for suffix, expected in (("", False), ("&require_auth=password", False), ("&require_auth=scram-sha-256", True)):
            dsn = DSN.split("&require_auth=")[0] + suffix
            with self.subTest(expected=expected, suffix=suffix):
                self.assertEqual(self.check({p.RUNTIME_DSN: dsn})["ok"], expected)

    def test_meta_must_share_the_explicit_restricted_local_database(self):
        self.assertTrue(self.check({p.RUNTIME_DSN: DSN, p.META_DSN: DSN})["ok"])
        self.assertFalse(self.check({p.META_DSN: DSN})["ok"])
        self.assertFalse(self.check({p.RUNTIME_DSN: DSN, p.META_DSN: DSN.replace("/pilot?", "/other?")})["ok"])

    def test_admin_alias_and_unknown_database_setting_are_rejected(self):
        for name in (*p.FORBIDDEN_SETTINGS, "NEXUS_ALTERNATE_ADMIN_URL", "NEXUS_OTHER_DSN"):
            with self.subTest(name=name):
                self.assertFalse(self.check({name: DSN})["ok"])

    def test_bootstrap_and_startup_side_effect_flags_rejected_by_name_only(self):
        for name in p.FORBIDDEN_FLAGS:
            with self.subTest(name=name):
                result = self.check({name: "1"})
                self.assertFalse(result["ok"])
                self.assertEqual(result["blocked_flags"], [name])
                self.assertTrue(self.check({name: "0"})["ok"])

    def test_finite_and_normal_refresh_profiles_are_distinct(self):
        env = google_environment() | {"NEXUS_GOOGLE_READ_REFRESH_ENABLED": "1"}
        self.assertTrue(self.check(env)["ok"])
        env["NEXUS_OPERATOR_PILOT_REFRESH_ENABLED"] = "1"
        self.assertFalse(self.check(env)["ok"])
        env["NEXUS_GOOGLE_READ_REFRESH_ENABLED"] = "0"
        self.assertFalse(self.check(env)["ok"])
        env.update(NEXUS_OPERATOR_PILOT_PROFILE="two-hour-v1", NEXUS_OPERATOR_PILOT_RUN_ID="run-1")
        self.assertTrue(self.check(env)["ok"])
        for name in ("NEXUS_OPERATOR_PILOT_CANCEL_ENABLED", "NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED"):
            with self.subTest(name=name):
                self.assertTrue(self.check(env | {name: "1"})["ok"])
                self.assertFalse(self.check(google_environment() | {name: "1"})["ok"])
        env["NEXUS_GOOGLE_BINDINGS_JSON"] = json.dumps([["a", "b", "c", "d"], ["e", "f", "g", "h"]])
        self.assertFalse(self.check(env)["ok"])

    def test_unrecognized_flag_values_and_profiles_fail_closed(self):
        for name in ("NEXUS_GOOGLE_READ_REFRESH_ENABLED", "NEXUS_OPERATOR_PILOT_CANCEL_ENABLED"):
            self.assertFalse(self.check({name: "true"})["ok"])
        self.assertFalse(self.check({"NEXUS_OPERATOR_PILOT_PROFILE": "permanent"})["ok"])

    def test_external_https_origin_and_stable_distinct_keys_required(self):
        for origin in ("http://fixture.invalid", "https://localhost", "https://127.0.0.1",
                       "https://[::1]", "https://fixture.local", "https://fixture.invalid/",
                       "https://fixture.invalid:8765", "https://user@fixture.invalid"):
            with self.subTest(origin=origin):
                self.assertFalse(self.check({"NEXUS_GOOGLE_ORIGIN": origin})["ok"])
        env = google_environment()
        env["NEXUS_GOOGLE_INDEX_KEY_B64"] = env["NEXUS_GOOGLE_ENCRYPTION_KEY_B64"]
        self.assertFalse(self.check(env)["ok"])

    def test_multi_role_policy_requires_exact_explicit_approval(self):
        self.assertFalse(self.check({"NEXUS_FAMILY_MULTI_ROLE_APPROVED": "0"})["ok"])
        env = {"NEXUS_FAMILY_MULTI_ROLE_APPROVED": "1", "NEXUS_FAMILY_SEND_ALLOWED_ROLES": "PAI,MAE"}
        self.assertTrue(self.check(env)["ok"])
        for roles in ("PAI,MEDICO", "PAI,PAI", "MAE", "PAI, MAE"):
            self.assertFalse(self.check(env | {"NEXUS_FAMILY_SEND_ALLOWED_ROLES": roles})["ok"])

    def test_invalid_mapping_and_unicode_fail_safely(self):
        for env in (None, [], {"NEXUS_SECRET": "\ud800"}, {"NEXUS_SECRET": 1},
                    {"NEXUS_SECRET": "x\x00y"}, {"LD_PRELOAD": "anything"}):
            with self.subTest(kind=type(env).__name__):
                self.assertFalse(self.check(env)["ok"])

    def test_report_never_contains_secret_and_cannot_make_external_calls(self):
        secret = "sentinel-secret-should-never-appear"
        env = google_environment() | {"NEXUS_GOOGLE_CLIENT_SECRET": secret,
            "NEXUS_GOOGLE_ORIGIN": "https://" + secret + ".invalid",
            "NEXUS_GOOGLE_ENROLLMENT_ENABLED": secret}
        env.update(NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED="1",
                   NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON=json.dumps([write_mapping() | {"enrollment_reference": secret}]))
        stdout, stderr = io.StringIO(), io.StringIO()
        with ExitStack() as stack:
            forbidden = [stack.enter_context(patch(name, side_effect=AssertionError("Unexpected I/O")))
                         for name in ("socket.create_connection", "socket.socket.connect",
                                      "subprocess.Popen", "urllib.request.urlopen", "psycopg.connect")]
            stack.enter_context(redirect_stdout(stdout))
            stack.enter_context(redirect_stderr(stderr))
            result = self.check(env)
        self.assertNotIn(secret, json.dumps(result) + stdout.getvalue() + stderr.getvalue())
        for mock in forbidden:
            mock.assert_not_called()

    def test_platform_dependencies_and_scram_support_are_checked_offline(self):
        for changes in ({"system": "Windows"}, {"python_version": (3, 10, 8)},
                        {"libpq_version": 150000}, {"require_auth_supported": False},
                        {"packages": {}}, {"packages": runtime()["packages"] | {"gunicorn": "1.0"}}):
            with self.subTest(fields=list(changes)):
                self.assertFalse(p.check_environment({}, runtime=runtime() | changes)["ok"])


class PrivateFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.path = self.folder / "private.json"
        self.write('{"NEXUS_OPERATOR_SUPERVISOR_ENABLED":"0"}')

    def write(self, content):
        self.path.write_text(content, encoding="utf-8")
        self.path.chmod(0o600)

    def reject(self, path=None):
        with self.assertRaises(p.PrivateEnvironmentError) as error:
            p.load_private_environment(path or self.path)
        self.assertEqual(str(error.exception), "Private configuration file rejected.")
        self.assertIsNone(error.exception.__cause__)

    def test_private_json_is_literal_not_a_shell_or_environment_source(self):
        self.write(json.dumps({"NEXUS_CLIENT_SECRET": "$(untrusted) $HOME `untrusted`"}))
        self.assertEqual(p.load_private_environment(self.path),
                         {"NEXUS_CLIENT_SECRET": "$(untrusted) $HOME `untrusted`"})

    def test_invalid_content_duplicate_keys_and_oversize_have_safe_errors(self):
        for content in ("secret-fragment-invalid-json", "[]", "{}\ntrailing",
                        '{"NEXUS_A":"1","NEXUS_A":"0"}', '{"NEXUS_A":null}',
                        '{"NEXUS_A":"\\ud800"}', '{"LD_PRELOAD":"secret"}',
                        " " * (p.MAX_ENV_BYTES + 1)):
            self.write(content)
            self.reject()

    def test_permissions_owner_and_checkout_location_are_rejected(self):
        self.path.chmod(0o644)
        self.reject()
        self.path.chmod(0o600)
        with patch.object(p.os, "getuid", return_value=os.getuid() + 1):
            self.reject()
        with patch.object(p, "CHECKOUT_ROOT", self.folder):
            self.reject()

    def test_symlink_final_component_parent_and_hardlink_rejected(self):
        link = self.folder / "link.json"
        link.symlink_to(self.path)
        self.reject(link)
        parent = self.folder / "linked-parent"
        parent.symlink_to(self.folder, target_is_directory=True)
        self.reject(parent / self.path.name)
        os.link(self.path, self.folder / "hardlink.json")
        self.reject()

    def test_fifo_and_directory_rejected_without_blocking(self):
        fifo = self.folder / "pipe"
        os.mkfifo(fifo, 0o600)
        self.reject(fifo)
        self.reject(self.folder)

    def test_mutation_during_read_rejected(self):
        real_read = os.read
        def changed(fd, size):
            result = real_read(fd, size)
            self.path.chmod(0o644)
            return result
        with patch.object(p.os, "read", side_effect=changed):
            self.reject()


if __name__ == "__main__":
    unittest.main()
