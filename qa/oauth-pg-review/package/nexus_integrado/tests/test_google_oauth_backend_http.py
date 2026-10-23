"""Integrated local HTTP tests; fake Google/vault and synthetic identities only."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import socket
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from http.client import HTTPConnection
from wsgiref.simple_server import make_server, WSGIRequestHandler

from nexus_adaptacao.google_oauth_backend_http import (
    GoogleOAuthBackend, OperatorContext, VerifiedAccountBinding, VaultReceipt,
    MemoryIntentStore, application,
)
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight

NOW = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)
SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
ORIGIN = "https://nexus-test.example.invalid"
REDIRECT = ORIGIN + "/oauth/google/callback"
CODE = "synthetic-code-1234567890"
ACCESS = "synthetic_access_" + "a" * 40
REFRESH = "synthetic_refresh_" + "r" * 40
SECRET = "synthetic-client-secret"


class FakeFlow:
    def __init__(self, owner, config, **kwargs):
        owner.factory_calls.append((config, kwargs))
        self.owner = owner
        self.credentials = SimpleNamespace(
            token=ACCESS, refresh_token=REFRESH, granted_scopes=[SCOPE],
            expiry=NOW + timedelta(hours=1))

    def fetch_token(self, **kwargs):
        self.owner.exchange_calls.append(kwargs)
        if self.owner.provider_error:
            raise TimeoutError(CODE + ACCESS + SECRET)


class FakeVault:
    def __init__(self):
        self.calls = []
        self.error = False
        self.wrong = False

    def store(self, tokens, binding):
        # Do not keep sensitive tokens even in this fake.
        self.calls.append((tokens.clinic_id, tokens.calendar_id,
                           tokens.granted_scopes, binding.google_account))
        if self.error:
            raise TimeoutError(ACCESS + REFRESH)
        return VaultReceipt("other" if self.wrong else binding.clinic_id,
                            binding.calendar_id, True)


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = NOW
        self.ctx = OperatorContext(
            "s" * 48, "operator-test", "clinic-test", "test-calendar@example.invalid",
            "synthetic-account-subject", "c" * 48, NOW + timedelta(minutes=30))
        self.preflight = GoogleOAuthReadOnlyPreflight(
            Path(self.tmp.name) / "state.sqlite", allowed_calendars_by_clinic={
                self.ctx.clinic_id: (self.ctx.calendar_id,)},
            client_id="synthetic.apps.googleusercontent.com", redirect_uri=REDIRECT)
        self.client = GoogleWebClientSecret(self.preflight.client_id, SECRET, REDIRECT)
        self.factory_calls, self.exchange_calls = [], []
        self.provider_error = False
        self.verify_error, self.verify_wrong = False, False
        self.vault, self.store = FakeVault(), MemoryIntentStore()
        self.app = self.build()

    def resolve(self, environ):
        # Only this test fixture accepts a synthetic cookie. Production host must
        # use server-side authenticated authorization, never this fake resolver.
        if environ.get("HTTP_COOKIE") != "synthetic_session=known":
            raise PermissionError("No test session")
        return self.ctx

    def verify(self, tokens, ctx):
        if self.verify_error:
            raise RuntimeError(ACCESS)
        return VerifiedAccountBinding(
            ctx.clinic_id, ctx.calendar_id,
            "wrong-account" if self.verify_wrong else ctx.expected_google_account)

    def build(self, **changes):
        kwargs = dict(preflight=self.preflight, client=self.client,
                      resolve_operator=self.resolve, verify_account=self.verify,
                      vault=self.vault, intents=self.store,
                      flow_factory=lambda *a, **kw: FakeFlow(self, *a, **kw),
                      exchange_enabled=True, clock=lambda: self.now)
        kwargs.update(changes)
        return GoogleOAuthBackend(**kwargs)

    def call(self, path="/oauth/google/start", method="POST", query="", **changes):
        env = {"PATH_INFO": path, "REQUEST_METHOD": method, "QUERY_STRING": query,
               "wsgi.url_scheme": "https", "HTTP_HOST": urlsplit(ORIGIN).netloc,
               "HTTP_ORIGIN": ORIGIN, "HTTP_X_CSRF_TOKEN": self.ctx.csrf_token,
               "HTTP_COOKIE": "synthetic_session=known", "CONTENT_LENGTH": "0",
               "wsgi.input": BytesIO(b"")}
        env.update(changes)
        capture = {}
        def start(status, headers):
            capture.update(status=int(status.split()[0]), headers=dict(headers))
        body = b"".join(self.app(env, start))
        capture["body"] = json.loads(body)
        self.assertNotIn(SECRET, body.decode())
        self.assertNotIn(CODE, body.decode())
        self.assertNotIn(ACCESS, body.decode())
        self.assertNotIn(REFRESH, body.decode())
        self.assertEqual("no-store", capture["headers"]["Cache-Control"])
        self.assertEqual("no-referrer", capture["headers"]["Referrer-Policy"])
        return capture

    def begin(self):
        r = self.call()
        self.assertEqual(303, r["status"])
        query = parse_qs(urlsplit(r["headers"]["Location"]).query)
        self.assertEqual([REDIRECT], query["redirect_uri"])
        self.assertEqual([SCOPE], query["scope"])
        self.assertEqual(["S256"], query["code_challenge_method"])
        self.assertNotIn("code_verifier", query)
        return query["state"][0]

    def callback(self, state, **changes):
        return self.call(urlsplit(REDIRECT).path, "GET",
                         urlencode({"state": state, "code": CODE}), **changes)

    def test_full_chain_and_no_google_connected_claim(self):
        state = self.begin()
        result = self.callback(state)
        self.assertEqual(200, result["status"])
        self.assertTrue(result["body"]["token_storage_acknowledged"])
        self.assertFalse(result["body"]["google_connected"])
        self.assertFalse(result["body"]["production_ready"])
        self.assertEqual(0, result["body"]["calendar_writes"])
        self.assertEqual(1, len(self.factory_calls))
        self.assertEqual(1, len(self.exchange_calls))
        self.assertEqual(1, len(self.vault.calls))
        self.assertGreaterEqual(len(self.factory_calls[0][1]["code_verifier"]), 43)

    def test_replay_cannot_exchange_or_store_twice(self):
        state = self.begin()
        self.assertEqual(200, self.callback(state)["status"])
        self.assertEqual(403, self.callback(state)["status"])
        self.assertEqual(1, len(self.exchange_calls))
        self.assertEqual(1, len(self.vault.calls))

    def test_wrong_session_does_not_burn_legitimate_intent(self):
        state = self.begin()
        original = self.ctx
        self.ctx = replace(original, session_id="x" * 48)
        self.assertEqual(403, self.callback(state)["status"])
        self.ctx = original
        self.assertEqual(200, self.callback(state)["status"])

    def test_changed_operator_or_expected_account_rejected(self):
        for change in ({"operator_id": "other"}, {"expected_google_account": "other"}):
            with self.subTest(change=change):
                state, original = self.begin(), self.ctx
                self.ctx = replace(original, **change)
                self.assertEqual(403, self.callback(state)["status"])
                self.ctx = original
        self.assertEqual([], self.exchange_calls)

    def test_unallowed_clinic_calendar_rejected(self):
        for change in ({"clinic_id": "foreign"}, {"calendar_id": "primary"}):
            with self.subTest(change=change):
                original = self.ctx
                self.ctx = replace(original, **change)
                self.assertEqual(401, self.call()["status"])
                self.ctx = original

    def test_no_auth_header_can_replace_authenticated_session(self):
        r = self.call(HTTP_COOKIE="", HTTP_X_OPERATOR_ID="operator-test",
                      HTTP_X_CLINIC_ID="clinic-test")
        self.assertEqual(401, r["status"])

    def test_csrf_origin_body_query_and_transfer_rejected(self):
        for kwargs in ({"HTTP_X_CSRF_TOKEN": "wrong"}, {"HTTP_X_CSRF_TOKEN": "☃"},
                       {"HTTP_ORIGIN": "https://evil.invalid"}, {"CONTENT_LENGTH": "1"},
                       {"HTTP_TRANSFER_ENCODING": "chunked"}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(403, self.call(**kwargs)["status"])
        self.assertEqual(400, self.call(query="clinic_id=other")["status"])
        self.assertEqual([], self.factory_calls)

    def test_host_and_scheme_pinned_no_forwarded_override(self):
        self.assertEqual(400, self.call(HTTP_HOST="evil.invalid")["status"])
        self.assertEqual(400, self.call(**{"wsgi.url_scheme": "http",
                                         "HTTP_X_FORWARDED_PROTO": "https"})["status"])

    def test_expired_intent_and_session_fail_before_exchange(self):
        state = self.begin()
        self.now += timedelta(minutes=11)
        self.assertEqual(403, self.callback(state)["status"])
        self.now += timedelta(hours=1)
        self.assertEqual(401, self.call()["status"])
        self.assertEqual([], self.exchange_calls)

    def test_duplicate_state_unknown_and_malformed_callback(self):
        state = self.begin()
        queries = [urlencode({"state": "u" * 43, "code": CODE}),
                   f"state={state}&state={state}&code={CODE}",
                   f"state={state}&code={CODE}&error=access_denied",
                   f"state={state}&code=%ZZ", f"state={state}&code={CODE}&clinic_id=evil"]
        for query in queries:
            with self.subTest(query=query):
                self.assertEqual(403, self.call(urlsplit(REDIRECT).path, "GET", query)["status"])
        self.assertEqual([], self.exchange_calls)

    def test_denial_burns_state_and_never_calls_provider(self):
        state = self.begin()
        r = self.call(urlsplit(REDIRECT).path, "GET", urlencode({
            "state": state, "error": "access_denied"}))
        self.assertEqual(403, r["status"])
        self.assertEqual(403, self.callback(state)["status"])
        self.assertEqual([], self.exchange_calls)
        self.assertEqual([], self.vault.calls)

    def test_provider_timeout_is_redacted_and_nonreplayable(self):
        state = self.begin()
        self.provider_error = True
        self.assertEqual(403, self.callback(state)["status"])
        self.provider_error = False
        self.assertEqual(403, self.callback(state)["status"])
        self.assertEqual(1, len(self.exchange_calls))
        self.assertEqual([], self.vault.calls)

    def test_unverified_or_wrong_account_never_stored(self):
        for flag in ("verify_error", "verify_wrong"):
            state = self.begin()
            setattr(self, flag, True)
            self.assertEqual("account_binding_unverified", self.callback(state)["body"]["error"])
            setattr(self, flag, False)
        self.assertEqual([], self.vault.calls)

    def test_vault_unknown_is_not_retried_or_claimed_connected(self):
        state = self.begin()
        self.vault.error = True
        result = self.callback(state)
        self.assertEqual(503, result["status"])
        self.assertTrue(result["body"]["reconciliation_required"])
        self.assertFalse(result["body"]["google_connected"])
        self.assertEqual(403, self.callback(state)["status"])
        self.assertEqual(1, len(self.vault.calls))
        self.assertEqual(409, self.call()["status"])
        self.ctx = replace(self.ctx, session_id="new-session" * 5)
        self.assertEqual(409, self.call()["status"])

    def test_parallel_intent_cannot_exchange_after_unknown_storage(self):
        first, second = self.begin(), self.begin()
        self.vault.error = True
        self.assertEqual(503, self.callback(first)["status"])
        self.assertEqual(409, self.callback(second)["status"])
        self.assertEqual(1, len(self.exchange_calls))

    def test_wrong_vault_receipt_fails_closed(self):
        state = self.begin()
        self.vault.wrong = True
        self.assertEqual(503, self.callback(state)["status"])

    def test_store_capacity_fail_closed(self):
        self.app = self.build(intents=MemoryIntentStore(capacity=1))
        self.begin()
        self.assertEqual(503, self.call()["status"])

    def test_disabled_and_unconfigured_application_no_auth_side_effect(self):
        self.app = self.build(exchange_enabled=False)
        self.assertEqual(503, self.call()["status"])
        self.app = application
        self.assertEqual(503, self.call()["status"])
        self.assertEqual([], self.factory_calls)

    def test_status_and_method_boundaries(self):
        self.assertEqual(405, self.call(method="GET")["status"])
        self.assertEqual(404, self.call(path="/unrelated")["status"])
        r = self.call("/oauth/google/status", "GET")
        self.assertFalse(r["body"]["google_connected"])
        self.assertFalse(r["body"]["production_ready"])

    def test_dependency_and_redirect_mismatch_rejected(self):
        with self.assertRaises(TypeError):
            self.build(flow_factory=None)
        with self.assertRaises(ValueError):
            self.build(client=GoogleWebClientSecret(self.client.client_id, SECRET,
                                                   ORIGIN + "/other-callback"))

    def test_real_loopback_http_chain_with_fake_tls_termination_and_provider(self):
        # Actual HTTP socket, no redirect followed to Google. This wrapper models
        # trusted TLS termination only; it does NOT test TLS/proxy configuration.
        original = socket.socket.connect
        def restricted(sock, address):
            if not isinstance(address, tuple) or address[0] != "127.0.0.1":
                raise AssertionError("External network forbidden")
            return original(sock, address)
        log_calls = []
        class NoQueryLogs(WSGIRequestHandler):
            def log_message(self, format, *args):
                # Do not retain server request line, query, codes or cookies.
                log_calls.append("request_completed")
        def trusted_proxy_model(environ, start_response):
            environ["wsgi.url_scheme"] = "https"
            return self.app(environ, start_response)
        with patch.object(socket.socket, "connect", restricted):
            with make_server("127.0.0.1", 0, trusted_proxy_model,
                             handler_class=NoQueryLogs) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    headers = {"Host": urlsplit(ORIGIN).netloc,
                               "Cookie": "synthetic_session=known", "Origin": ORIGIN,
                               "X-CSRF-Token": self.ctx.csrf_token}
                    conn.request("POST", "/oauth/google/start", body=b"", headers=headers)
                    response = conn.getresponse()
                    self.assertEqual(303, response.status)
                    state = parse_qs(urlsplit(response.getheader("Location")).query)["state"][0]
                    response.read()
                    conn.request("GET", "/oauth/google/callback?" + urlencode({
                        "state": state, "code": CODE}), headers=headers)
                    response = conn.getresponse()
                    self.assertEqual(200, response.status)
                    result = json.loads(response.read())
                    self.assertTrue(result["token_storage_acknowledged"])
                    self.assertFalse(result["google_connected"])
                    conn.close()
                finally:
                    server.shutdown()
                    worker.join(timeout=3)
        self.assertEqual(["request_completed"] * 2, log_calls)


if __name__ == "__main__":
    unittest.main()
