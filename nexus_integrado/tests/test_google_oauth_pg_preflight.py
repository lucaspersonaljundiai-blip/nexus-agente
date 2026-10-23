"""Injected PostgreSQL preflight contract tests; no real PG server/provider."""
from datetime import timedelta
from unittest.mock import patch
import unittest

from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage, EnvelopeCipher
import test_google_oauth_backend_http as fixtures
from test_google_oauth_pg_storage import ContractDatabase, FixtureKeys


class PGPreflightTests(unittest.TestCase):
    def setUp(self):
        self.db = ContractDatabase()
        self.storage = self.make_storage()
        self.preflight = self.make_preflight()
    def make_storage(self):
        return PostgresOAuthStorage(self.db.connect, EnvelopeCipher(FixtureKeys()),
                                    clock=lambda:fixtures.NOW, index_key=b"i"*32)
    def make_preflight(self, **changes):
        args = dict(allowed_calendars_by_clinic={"clinic-test": ("test-calendar@example.invalid",)},
                    client_id="synthetic.apps.googleusercontent.com", redirect_uri=fixtures.REDIRECT,
                    state_store=self.storage)
        args.update(changes)
        return GoogleOAuthReadOnlyPreflight(**args)
    def begin(self):
        return self.preflight.begin(clinic_id="clinic-test", calendar_id="test-calendar@example.invalid",
                                    now=fixtures.NOW, operator_authorized_upstream=True)
    def consume(self, started, **changes):
        args = dict(state=started.state, pkce_verifier=started.pkce_verifier, clinic_id="clinic-test",
                    calendar_id="test-calendar@example.invalid", now=fixtures.NOW, code_received=True)
        args.update(changes)
        return self.preflight.consume_callback(**args)

    def test_no_local_file_or_connection_constructor(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite forbidden")):
            self.preflight = self.make_preflight()
            self.assertIsNone(self.preflight.path)
            self.assertEqual(0, self.db.connections)
            self.consume(self.begin())

    def test_reconstructed_instance_consumes_once(self):
        started = self.begin()
        self.storage = self.make_storage()
        self.preflight = self.make_preflight()
        self.assertFalse(self.consume(started)["google_connected"])
        with self.assertRaises(PermissionError):
            self.consume(started)
        self.assertNotIn(started.state, repr(self.db.calls))
        self.assertNotIn(started.pkce_verifier, repr(self.db.calls))

    def test_wrong_pkce_preserves_correct_intent(self):
        started = self.begin()
        with self.assertRaises(PermissionError):
            self.consume(started, pkce_verifier="x"*64)
        self.consume(started)

    def test_all_binding_claims_are_enforced(self):
        for change in [dict(client_id="other.apps.googleusercontent.com"),
                       dict(redirect_uri="https://other.example.invalid/callback"),
                       dict(allowed_calendars_by_clinic={"clinic-other": ("test-calendar@example.invalid",)})]:
            started = self.begin()
            other = self.make_preflight(**change)
            with self.assertRaises(PermissionError):
                other.consume_callback(state=started.state, pkce_verifier=started.pkce_verifier,
                    clinic_id="clinic-other" if "allowed_calendars_by_clinic" in change else "clinic-test",
                    calendar_id="test-calendar@example.invalid", now=fixtures.NOW, code_received=True)
            self.consume(started)

    def test_expired_burns_even_if_clock_later_regresses(self):
        started = self.begin()
        with self.assertRaises(PermissionError):
            self.consume(started, now=fixtures.NOW + timedelta(minutes=11))
        with self.assertRaises(PermissionError):
            self.consume(started, now=fixtures.NOW)

    def test_denial_and_missing_code_burn(self):
        for args in [dict(callback_error=True), dict(code_received=False)]:
            started = self.begin()
            with self.assertRaises(PermissionError):
                self.consume(started, **args)
            with self.assertRaises(PermissionError):
                self.consume(started)

    def test_commit_unknown_never_retried(self):
        started = self.begin()
        before = self.db.connections
        self.db.fail_commit = True
        with self.assertRaises(RuntimeError):
            self.consume(started)
        self.assertEqual(before+1, self.db.connections)
        self.db.fail_commit = False
        with self.assertRaises(PermissionError):
            self.consume(started)

    def test_invalid_provider_and_ambiguous_path_rejected(self):
        for args in [dict(state_store=object()), dict(db_path="must-not-create.sqlite")]:
            with self.assertRaises(ValueError):
                self.make_preflight(**args)
        class NoConfirmation:
            def issue_preflight(self, **kw):
                pass
            def consume_preflight(self, **kw):
                return 1
        self.preflight = self.make_preflight(state_store=NoConfirmation())
        with self.assertRaises(PermissionError):
            self.consume(self.begin())

    def test_allowlist_gate_before_provider_io(self):
        with self.assertRaises(PermissionError):
            self.preflight.begin(clinic_id="clinic-test", calendar_id="primary", now=fixtures.NOW,
                                 operator_authorized_upstream=True)
        self.assertEqual(0, self.db.connections)

    def test_whole_http_flow_without_sqlite_path(self):
        f = fixtures.BackendTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.preflight, f.vault, f.store = self.preflight, self.storage, self.storage
        f.app = f.build()
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite forbidden")):
            state = f.begin()
            # New adapters/WSGI application share only fake DB rows, not intent objects.
            self.storage = self.make_storage()
            f.preflight = self.make_preflight()
            f.vault = f.store = self.storage
            f.app = f.build()
            result = f.callback(state)
            self.assertEqual(200, result["status"])
            self.assertFalse(result["body"]["google_connected"])
            self.assertEqual(403, f.callback(state)["status"])
            self.assertEqual(1, len(self.db.data["tokens"]))
            self.assertEqual({}, self.db.data["preflight"])

if __name__ == "__main__":
    unittest.main()
