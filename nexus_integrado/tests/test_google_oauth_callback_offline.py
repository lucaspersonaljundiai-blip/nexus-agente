"""Local-only OAuth callback safety and no-credential verification tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
import sqlite3
import unittest

from nexus_adaptacao.google_oauth_callback_offline import (
    parse_google_callback_query, consume_google_callback_offline,
)
from nexus_adaptacao.google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight,
)

NOW = datetime(2026,10,21,18,0,tzinfo=timezone.utc)
CLIENT = "fictional-123.apps.googleusercontent.com"
CAL = "nexus-tests@group.calendar.google.com"
SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
CODE = "4/0MockOnlyGoogleOAuthCode1234567890"


class GoogleOAuthCallbackOfflineTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"google-preflight.sqlite"
        self.broker = GoogleOAuthReadOnlyPreflight(
            self.path, client_id=CLIENT,
            redirect_uri="https://nexus.invalid/google/callback",
            allowed_calendars_by_clinic={
                "clinic-a":(CAL,),
                "clinic-b":("other-tests@group.calendar.google.com",),
            })
        self.started = self.broker.begin(
            clinic_id="clinic-a", calendar_id=CAL, now=NOW,
            operator_authorized_upstream=True)

    def query(self, **changes):
        params = dict(state=self.started.state, code=CODE, scope=SCOPE)
        params.update(changes)
        return urlencode(params)

    def consume(self, *, query=None, **changes):
        inputs=dict(preflight=self.broker, raw_query=self.query() if query is None else query,
                    expected_state=self.started.state,
                    server_pkce_verifier=self.started.pkce_verifier,
                    clinic_id="clinic-a", calendar_id=CAL,
                    now=NOW+timedelta(minutes=1))
        inputs.update(changes)
        return consume_google_callback_offline(**inputs)

    def test_success_burns_state_but_does_not_connect_google(self):
        verdict=self.consume()
        self.assertTrue(verdict["state_consumed"])
        self.assertFalse(verdict["google_connected"])
        self.assertFalse(verdict["code_exchanged"])
        self.assertFalse(verdict["provider_identity_verified"])
        self.assertTrue(verdict["requires_server_sdk_code_exchange"])
        self.assertEqual(verdict["calendar_reads"],0)
        self.assertEqual(verdict["calendar_writes"],0)
        with self.assertRaises(PermissionError):
            self.consume()

    def test_auth_code_and_state_redacted_from_repr(self):
        parsed=parse_google_callback_query(self.query())
        self.assertTrue(parsed.received_code)
        self.assertTrue(parsed.scope_returned)
        self.assertNotIn(CODE,repr(parsed))
        self.assertNotIn(self.started.state,repr(parsed))
        self.assertNotIn(self.started.pkce_verifier,repr(parsed))
        self.assertNotIn(CODE,repr(self.consume()))

    def test_valid_optional_google_params_are_accepted(self):
        parsed=parse_google_callback_query(
            self.query(authuser="0",prompt="consent"))
        self.assertTrue(parsed.received_code)
        parsed=parse_google_callback_query(
            self.query(hd="example.invalid"))
        self.assertTrue(parsed.received_code)

    def test_missing_scope_is_not_proof_of_scope_grant(self):
        result=parse_google_callback_query(
            urlencode(dict(state=self.started.state,code=CODE)))
        self.assertFalse(result.scope_returned)
        self.assertTrue(result.received_code)
        self.assertFalse(self.consume(
            query=urlencode(dict(state=self.started.state,code=CODE)))
            ["google_connected"])

    def test_duplicate_state_code_and_scope_are_denied(self):
        for key,val in (("state",self.started.state),("code",CODE),
                        ("scope",SCOPE)):
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.consume(query=self.query()+"&"+urlencode({key:val}))
        self.assertTrue(self.consume()["state_consumed"])

    def test_wrong_state_does_not_consume_session(self):
        other=self.broker.begin(
            clinic_id="clinic-a",calendar_id=CAL,now=NOW,
            operator_authorized_upstream=True)
        with self.assertRaises(PermissionError):
            self.consume(query=self.query(state=other.state))
        with self.assertRaises(PermissionError):
            self.consume(expected_state=other.state)
        self.assertTrue(self.consume()["state_consumed"])

    def test_cross_clinic_or_calendar_or_pkce_mismatch_denied(self):
        with self.assertRaises(PermissionError):
            self.consume(clinic_id="clinic-b",
                         calendar_id="other-tests@group.calendar.google.com")
        with self.assertRaises(PermissionError):
            self.consume(calendar_id="unlisted@group.calendar.google.com")
        with self.assertRaises(PermissionError):
            self.consume(server_pkce_verifier="A"*86)
        self.assertTrue(self.consume()["state_consumed"])

    def test_google_denial_consumes_state_without_connecting(self):
        denial=urlencode(dict(state=self.started.state,
                              error="access_denied",
                              error_description="user declined"))
        with self.assertRaises(PermissionError):
            self.consume(query=denial)
        with self.assertRaises(PermissionError):
            self.consume()

    def test_mixed_error_and_code_is_rejected_without_consuming(self):
        with self.assertRaises(PermissionError):
            self.consume(query=self.query(error="access_denied"))
        self.assertTrue(self.consume()["state_consumed"])

    def test_deny_unknown_and_tricky_query_params(self):
        for suffix in (
            "&clinic_id=clinic-b", "&redirect_uri=https://evil.invalid",
            "&access_token=secret", "&state",
            "&hub.mode=subscribe",
        ):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self.consume(query=self.query()+suffix)
        self.assertTrue(self.consume()["state_consumed"])

    def test_malformed_percent_encoding_is_blocked(self):
        for q in (self.query()+"&bad=%ZZ",
                  self.query()+"&bad=%0",
                  self.query().replace("code=4%2F","code=4%ZZ"),
                  self.query()+"#evil",
                  "?"+self.query()):
            with self.subTest(q=q[-20:]),self.assertRaises(ValueError):
                self.consume(query=q)
        self.assertTrue(self.consume()["state_consumed"])

    def test_scope_escalation_cannot_be_accepted(self):
        for other in (
            "https://www.googleapis.com/auth/calendar",
            "https://www.googleapis.com/auth/calendar.events",
            SCOPE+" https://www.googleapis.com/auth/calendar",
        ):
            with self.subTest(scope=other),self.assertRaises(PermissionError):
                self.consume(query=self.query(scope=other))
        self.assertTrue(self.consume()["state_consumed"])

    def test_encoded_control_character_is_denied(self):
        with self.assertRaises(ValueError):
            self.consume(query=self.query(code="4/MockCode\nInjection"))
        self.assertTrue(self.consume()["state_consumed"])

    def test_invalid_authuser_and_prompt(self):
        for params in ({"authuser":"attacker"}, {"authuser":"1000"},
                       {"prompt":"evil"}, {"prompt":"none,consent"}):
            with self.subTest(params=params),self.assertRaises(ValueError):
                self.consume(query=self.query(**params))
        self.assertTrue(self.consume()["state_consumed"])

    def test_missing_code_and_empty_code_rejected(self):
        for query in (urlencode(dict(state=self.started.state)),
                      self.query(code=""), self.query(code="x")):
            # Missing codes are authorization denials; empty codes are
            # malformed input. Both must fail closed with no consumed state.
            with self.subTest(query=query[-15:]),self.assertRaises(
                    (ValueError, PermissionError)):
                self.consume(query=query)
        self.assertTrue(self.consume()["state_consumed"])

    def test_invalid_error_description_never_reflected(self):
        for q in (self.query(error_description="surprise"),
                  self.query(error_uri="https://evil.invalid")):
            with self.subTest(q=q[-20:]),self.assertRaises(PermissionError):
                self.consume(query=q)
        self.assertTrue(self.consume()["state_consumed"])

    def test_replay_after_new_preflight_object_is_blocked(self):
        self.consume()
        new_broker=GoogleOAuthReadOnlyPreflight(
            self.path,client_id=CLIENT,
            redirect_uri="https://nexus.invalid/google/callback",
            allowed_calendars_by_clinic={"clinic-a":(CAL,)})
        with self.assertRaises(PermissionError):
            self.consume(preflight=new_broker)

    def test_parallel_callbacks_at_most_one_consumes_state(self):
        def attempt(_):
            try:
                return self.consume()["state_consumed"]
            except PermissionError:
                return False
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes=list(pool.map(attempt,range(6)))
        self.assertEqual(outcomes.count(True),1)
        self.assertEqual(outcomes.count(False),5)

    def test_never_persists_auth_code_or_token(self):
        self.consume()
        db=self.path.read_bytes()
        for forbidden in (CODE.encode(),b"access_token",
                          b"refresh_token",b"Bearer ",b"patient"):
            self.assertNotIn(forbidden,db)
        with sqlite3.connect(self.path) as con:
            rows=con.execute("SELECT state FROM google_oauth_readonly_intents")
            self.assertEqual(rows.fetchone()[0],"consumed")

    def test_expired_callback_denied(self):
        with self.assertRaises(PermissionError):
            self.consume(now=NOW+timedelta(minutes=10))

    def test_big_or_non_ascii_query_rejected(self):
        for q in ("", "A"*8193, "☃", self.query()+"&new="+("A"*8192)):
            with self.subTest(q=q[:12]),self.assertRaises(ValueError):
                self.consume(query=q)
        self.assertTrue(self.consume()["state_consumed"])


class CallbackScopeProfileTests(unittest.TestCase):
    def test_scope_profile_is_server_selected_and_exact(self):
        from urllib.parse import urlencode
        from nexus_adaptacao.google_oauth_callback_offline import parse_google_callback_query
        scope = "https://www.googleapis.com/auth/calendar.events.readonly"
        for enabled in (False, True):
            expected = scope + ' openid' if enabled else scope
            query = lambda value: urlencode({'state':'s'*43, 'code':'synthetic-code-1234567890', 'scope':value})
            self.assertTrue(parse_google_callback_query(query(expected),
                identity_profile_enabled=enabled).scope_returned)
            rejected = [expected + ' email', expected + ' ' + scope,
                        expected + ' ', ' ' + expected, 'openid',
                        scope if enabled else scope + ' openid']
            for value in rejected:
                with self.subTest(enabled=enabled, value=value), self.assertRaises(PermissionError):
                    parse_google_callback_query(query(value), identity_profile_enabled=enabled)
        for invalid in (1, None, 'true'):
            with self.assertRaises(ValueError):
                parse_google_callback_query(query(scope), identity_profile_enabled=invalid)


if __name__=="__main__":
    unittest.main()
