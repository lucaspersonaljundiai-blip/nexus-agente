"""Google OAuth read-only preflight contract: no external calls or credentials."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
import sqlite3
import unittest

from nexus_adaptacao.google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight,
)

NOW = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
CAL = "nexus-tests@group.calendar.google.com"
CLIENT = "test-app-123.apps.googleusercontent.com"
REDIRECT = "https://nexus.example.invalid/oauth/google/callback"


class ReadOnlyOAuthPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "oauth_state.db"
        self.args = dict(db_path=self.db_path,
                         client_id=CLIENT, redirect_uri=REDIRECT,
                         allowed_calendars_by_clinic={"clinicA": (CAL,),
                                                      "clinicB": ("clinic-b@example.com",)})
        self.broker = GoogleOAuthReadOnlyPreflight(**self.args)

    def start(self, **changes):
        kw = dict(clinic_id="clinicA", calendar_id=CAL,
                  now=NOW, operator_authorized_upstream=True)
        kw.update(changes)
        return self.broker.begin(**kw)

    def callback(self, started, **changes):
        kw = dict(state=started.state, pkce_verifier=started.pkce_verifier,
                  clinic_id="clinicA", calendar_id=CAL,
                  now=NOW + timedelta(minutes=1), code_received=True)
        kw.update(changes)
        return self.broker.consume_callback(**kw)

    def test_start_requests_exactly_events_readonly_scope(self):
        out = self.start()
        u = urlsplit(out.authorization_url)
        self.assertEqual(u.scheme, "https")
        self.assertEqual(u.netloc, "accounts.google.com")
        self.assertEqual(u.path, "/o/oauth2/v2/auth")
        params = parse_qs(u.query)
        self.assertEqual(params["scope"],
                         ["https://www.googleapis.com/auth/calendar.events.readonly"])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["redirect_uri"], [REDIRECT])
        self.assertEqual(params["client_id"], [CLIENT])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["include_granted_scopes"], ["false"])
        self.assertEqual(params["access_type"], ["offline"])
        self.assertEqual(params["state"], [out.state])
        self.assertNotIn(out.pkce_verifier, out.authorization_url)
        self.assertEqual(out.provider_requests_made, 0)

    def test_pkce_challenge_is_expected_hash_not_verifier(self):
        import hashlib, base64
        out = self.start()
        query = parse_qs(urlsplit(out.authorization_url).query)
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(out.pkce_verifier.encode()).digest()
        ).rstrip(b"=").decode()
        self.assertEqual(query["code_challenge"], [expected])

    def test_success_is_preflight_not_google_connection(self):
        out = self.start()
        result = self.callback(out)
        self.assertTrue(result["code_must_be_exchanged_by_trusted_library"])
        self.assertFalse(result["oauth_completed"])
        self.assertFalse(result["google_connected"])
        self.assertEqual(result["provider_requests_made"], 0)
        self.assertEqual(result["events_written"], 0)

    def test_no_approval_no_state_creation(self):
        with self.assertRaises(PermissionError):
            self.start(operator_authorized_upstream=False)
        with self.assertRaises(PermissionError):
            self.start(operator_authorized_upstream=1)
        with sqlite3.connect(self.db_path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM google_oauth_readonly_intents").fetchone()[0], 0)

    def test_primary_and_unknown_calendar_denied(self):
        for cal in ("primary", "other@example.com", "personal"):
            with self.subTest(cal=cal), self.assertRaises(PermissionError):
                self.start(calendar_id=cal)

    def test_trusted_calendar_allowlist_cannot_be_mutated(self):
        with self.assertRaises(TypeError):
            self.broker.allowed["clinicA"] = frozenset({"primary"})
        self.assertNotIn("primary", self.broker.allowed["clinicA"])
        supplied = {"clinicA": (CAL,)}
        isolated = GoogleOAuthReadOnlyPreflight(
            self.db_path, allowed_calendars_by_clinic=supplied,
            client_id=CLIENT, redirect_uri=REDIRECT)
        supplied["clinicA"] = ("primary",)
        self.assertEqual(isolated.allowed["clinicA"], frozenset({CAL}))

    def test_two_clinics_cannot_exchange_session(self):
        out = self.start()
        with self.assertRaises(PermissionError):
            self.callback(out, clinic_id="clinicB", calendar_id="clinic-b@example.com")
        self.assertEqual(self.callback(out)["state"], "consumed")

    def test_state_is_single_use_even_after_restart(self):
        out = self.start()
        self.callback(out)
        self.broker = GoogleOAuthReadOnlyPreflight(**self.args)
        with self.assertRaises(PermissionError):
            self.callback(out)

    def test_wrong_pkce_cannot_consume_legitimate_session(self):
        out = self.start()
        wrong = self.start()
        with self.assertRaises(PermissionError):
            self.callback(out, pkce_verifier=wrong.pkce_verifier)
        self.assertEqual(self.callback(out)["state"], "consumed")

    def test_invalid_state_and_missing_request_denied(self):
        out = self.start()
        for bad in ("x", "", out.state[:-1]+"!", "A"*43):
            with self.subTest(bad=bad), self.assertRaises(PermissionError):
                self.callback(out, state=bad)
        self.assertEqual(self.callback(out)["state"], "consumed")

    def test_exact_expiry_denied(self):
        out = self.start()
        with self.assertRaises(PermissionError):
            self.callback(out, now=NOW+timedelta(minutes=10))
        with self.assertRaises(PermissionError):
            self.callback(out, now=NOW+timedelta(minutes=11))

    def test_denied_provider_response_consumes_state(self):
        out = self.start()
        with self.assertRaises(PermissionError):
            self.callback(out, code_received=False, callback_error=True)
        with self.assertRaises(PermissionError):
            self.callback(out)

    def test_scope_does_not_claim_calendar_isolated_by_google(self):
        out = self.start()
        self.assertNotIn(CAL, out.authorization_url)
        self.assertNotIn("calendar.events", repr(self.broker.allowed))
        self.assertIn("clinicA", repr(self.broker.allowed))

    def test_no_sensitive_plaintext_state_or_verifier_persisted(self):
        out = self.start()
        data = self.db_path.read_bytes()
        self.assertNotIn(out.state.encode(), data)
        self.assertNotIn(out.pkce_verifier.encode(), data)
        self.assertNotIn(CLIENT.encode()+b":secret", data)
        self.assertNotIn(b"access_token", data)
        self.assertNotIn(b"refresh_token", data)
        self.assertNotIn(out.pkce_verifier, repr(out))
        self.assertNotIn(out.state, repr(out))

    def test_missing_or_invalid_clock_rejected(self):
        with self.assertRaises(ValueError):
            self.start(now=NOW.replace(tzinfo=None))
        out = self.start()
        with self.assertRaises(ValueError):
            self.callback(out, now=NOW.replace(tzinfo=None))

    def test_invalid_client_redirect_and_config_rejected(self):
        for bad in ("http://nexus.example.invalid/callback",
                    "https://nexus.example.invalid/callback?q=secret",
                    "https://x.example.invalid/a#fragment",
                    "https://u:p@example.invalid/callback"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                GoogleOAuthReadOnlyPreflight(**{**self.args, "redirect_uri": bad})
        for bad in ("fake-id", "", "some id.apps.googleusercontent.com", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                GoogleOAuthReadOnlyPreflight(**{**self.args, "client_id": bad})
        with self.assertRaises(ValueError):
            GoogleOAuthReadOnlyPreflight(**{
                **self.args, "allowed_calendars_by_clinic":{"clinicA":("primary",)}})

    def test_parallel_callback_claim_is_atomic(self):
        out = self.start()
        def consume(_):
            try:
                return self.callback(out)["state"]
            except PermissionError:
                return "denied"
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(consume, range(5)))
        self.assertEqual(results.count("consumed"), 1)
        self.assertEqual(results.count("denied"), 4)

    def test_callback_does_not_trust_boolean_types(self):
        out = self.start()
        with self.assertRaises(ValueError):
            self.callback(out, code_received=1)
        with self.assertRaises(ValueError):
            self.callback(out, callback_error="false")
        self.assertEqual(self.callback(out)["state"], "consumed")


if __name__ == "__main__":
    unittest.main()
