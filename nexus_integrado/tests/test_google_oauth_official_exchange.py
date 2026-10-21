"""Official Google OAuth exchange adapter tests: all token requests are MOCKED.

Tests validate a real-capable Google library boundary, not live consent or
Google identity. Never connect to the internet or save OAuth secrets.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlencode
import unittest

from nexus_adaptacao.google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight,
)
from nexus_adaptacao.google_oauth_official_exchange import (
    GoogleWebClientSecret, PendingClinicGoogleTokens,
    exchange_google_web_code_pending,
)

NOW = datetime(2026, 10, 21, 19, 0, tzinfo=timezone.utc)
CLIENT = "nexus-example-123.apps.googleusercontent.com"
SECRET = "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GOOGLE"
CALLBACK = "https://nexus.example.invalid/oauth/google/callback"
CAL = "nexus-tests@group.calendar.google.com"
SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
CODE = "4/0FICTIONAL-OAUTH-AUTHORIZATION-CODE-123456789"
TOKEN = "fake-access-token-from-sdk-no-google-request-123"
REFRESH = "fake-refresh-token-from-sdk-no-google-request-456"


class SimulatedFlow:
    def __init__(self, *, receipt):
        self.credentials = receipt
        self.redirect_uri = None
        self.received_code = None

    def fetch_token(self, *, code):
        self.received_code = code


class ExchangeAdapterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "oauth_intents.sqlite"
        self.preflight = GoogleOAuthReadOnlyPreflight(
            self.db, client_id=CLIENT, redirect_uri=CALLBACK,
            allowed_calendars_by_clinic={
                "clinic-a": (CAL,),
                "clinic-b": ("other@group.calendar.google.com",),
            },
        )
        self.begin = self.preflight.begin(
            clinic_id="clinic-a",calendar_id=CAL,
            now=NOW,operator_authorized_upstream=True,
        )
        self.client = GoogleWebClientSecret(
            client_id=CLIENT,client_secret=SECRET,redirect_uri=CALLBACK,
        )
        self.response = SimpleNamespace(
            token=TOKEN, refresh_token=REFRESH,
            granted_scopes=[SCOPE], expiry=NOW+timedelta(hours=1),
        )
        self.created_flows = []
        self.factory_calls = []

    def factory(self, config, **kwargs):
        self.factory_calls.append((config,kwargs))
        flow=SimulatedFlow(receipt=self.response)
        self.created_flows.append(flow)
        return flow

    def call(self, **overrides):
        values=dict(
            preflight=self.preflight, client=self.client,
            raw_callback_query=urlencode(
                {"state":self.begin.state,"code":CODE,"scope":SCOPE}),
            expected_state_from_server=self.begin.state,
            pkce_verifier_from_server=self.begin.pkce_verifier,
            clinic_id="clinic-a",calendar_id=CAL,now=NOW+timedelta(minutes=1),
            trusted_operator_approved=True,
            live_exchange_explicitly_enabled=True,
            flow_factory=self.factory,
        )
        values.update(overrides)
        return exchange_google_web_code_pending(**values)

    def test_opt_in_gates_default_to_deny_before_any_provider_call(self):
        for changes in (
            {"live_exchange_explicitly_enabled":False},
            {"trusted_operator_approved":False},
            {"trusted_operator_approved":1},
            {"live_exchange_explicitly_enabled":1},
        ):
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                self.call(**changes)
        self.assertFalse(self.factory_calls)
        self.assertEqual(self.call().oauth_code_exchanged,True)

    def test_official_flow_config_and_pkce_are_pinned(self):
        result=self.call()
        self.assertIsInstance(result,PendingClinicGoogleTokens)
        self.assertEqual(result.access_token,TOKEN)
        self.assertEqual(result.refresh_token,REFRESH)
        self.assertFalse(result.google_connected)
        self.assertFalse(result.google_account_verified)
        self.assertFalse(result.vault_storage_complete)
        self.assertFalse(result.patient_data_accessed)
        self.assertEqual(result.calendar_writes,0)
        config,kwargs=self.factory_calls[0]
        self.assertEqual(config["web"]["client_id"],CLIENT)
        self.assertEqual(config["web"]["client_secret"],SECRET)
        self.assertEqual(config["web"]["token_uri"],"https://oauth2.googleapis.com/token")
        self.assertEqual(config["web"]["redirect_uris"],[CALLBACK])
        self.assertEqual(kwargs["scopes"],[SCOPE])
        self.assertEqual(kwargs["code_verifier"],self.begin.pkce_verifier)
        self.assertEqual(kwargs["state"],self.begin.state)
        self.assertFalse(kwargs["autogenerate_code_verifier"])
        self.assertEqual(self.created_flows[0].received_code,CODE)
        self.assertEqual(self.created_flows[0].redirect_uri,CALLBACK)
        for sensitive in (TOKEN,REFRESH,CODE,SECRET,self.begin.state):
            self.assertNotIn(sensitive,repr(result))
        self.assertNotIn(SECRET,repr(self.client))

    def test_replay_blocked_after_success(self):
        self.call()
        with self.assertRaises(PermissionError):
            self.call()
        self.assertEqual(len(self.factory_calls),1)

    def test_wrong_clinic_or_calendar_denied_before_consuming_state(self):
        for change in (
            {"clinic_id":"clinic-b"},
            {"calendar_id":"primary"},
            {"calendar_id":"other@group.calendar.google.com"},
        ):
            with self.subTest(change=change),self.assertRaises(PermissionError):
                self.call(**change)
        self.assertEqual(len(self.factory_calls),0)
        self.assertFalse(self.call().google_connected)

    def test_config_mismatch_denied_before_consuming_state(self):
        for config in (
            GoogleWebClientSecret("other.apps.googleusercontent.com",SECRET,CALLBACK),
            GoogleWebClientSecret(CLIENT,SECRET,
                                  "https://other.example.invalid/callback"),
        ):
            with self.subTest(config=repr(config)),self.assertRaises(PermissionError):
                self.call(client=config)
        self.assertEqual(len(self.factory_calls),0)
        self.call()

    def test_wrong_server_session_or_pkce_denied(self):
        for kw in (
            {"expected_state_from_server":"INVALID_SESSION"},
            {"expected_state_from_server":None},
            {"pkce_verifier_from_server":"A"*86},
        ):
            with self.subTest(kw=kw),self.assertRaises(PermissionError):
                self.call(**kw)
        self.assertFalse(self.factory_calls)
        self.call()

    def test_user_declines_and_state_is_burned(self):
        denial=urlencode({"state":self.begin.state,"error":"access_denied"})
        with self.assertRaises(PermissionError):
            self.call(raw_callback_query=denial)
        with self.assertRaises(PermissionError):
            self.call()
        self.assertEqual(len(self.factory_calls),0)

    def test_sdk_transport_failure_redacted_and_not_retried(self):
        def fail(config,**kwargs):
            raise RuntimeError("GOOGLE_ERROR_BODY_WITH_"+SECRET)
        with self.assertRaises(PermissionError) as ctx:
            self.call(flow_factory=fail)
        self.assertNotIn(SECRET,str(ctx.exception))
        self.assertNotIn("GOOGLE_ERROR_BODY",str(ctx.exception))
        with self.assertRaises(PermissionError):
            self.call()
        self.assertFalse(self.factory_calls)

    def test_sdk_token_exchange_failure_redacted(self):
        def fail(config,**kwargs):
            class Failing:
                redirect_uri = ""
                def fetch_token(self,**kwargs):
                    raise RuntimeError("code="+CODE+" secret="+SECRET)
            return Failing()
        with self.assertRaises(PermissionError) as ctx:
            self.call(flow_factory=fail)
        self.assertNotIn(CODE,str(ctx.exception))
        self.assertNotIn(SECRET,str(ctx.exception))
        with self.assertRaises(PermissionError):
            self.call()

    def test_wrong_granted_scope_rejected(self):
        for granted in ([SCOPE,"https://www.googleapis.com/auth/calendar"],
                        ["https://www.googleapis.com/auth/calendar.events"],
                        [],None):
            with self.subTest(granted=granted):
                self.begin=self.preflight.begin(
                    clinic_id="clinic-a",calendar_id=CAL,now=NOW,
                    operator_authorized_upstream=True)
                self.response=SimpleNamespace(
                    token=TOKEN,refresh_token=REFRESH,
                    granted_scopes=granted,expiry=NOW+timedelta(hours=1))
                with self.assertRaises(PermissionError):
                    self.call()

    def test_expiry_near_or_beyond_margin_fails_closed(self):
        for expiry in (NOW, NOW+timedelta(minutes=5),None):
            with self.subTest(expiry=expiry):
                self.begin=self.preflight.begin(
                    clinic_id="clinic-a",calendar_id=CAL,now=NOW,
                    operator_authorized_upstream=True)
                self.response=SimpleNamespace(
                    token=TOKEN,refresh_token=REFRESH,
                    granted_scopes=[SCOPE],expiry=expiry)
                with self.assertRaises(PermissionError):
                    self.call()

    def test_naive_utc_expiry_accepted_as_google_auth_utc(self):
        self.response.expiry=(NOW+timedelta(hours=1)).replace(tzinfo=None)
        result=self.call()
        self.assertEqual(result.expires_at.tzinfo,timezone.utc)

    def test_refresh_token_required_for_persistent_enrollment(self):
        self.response.refresh_token=None
        with self.assertRaises(PermissionError):
            self.call()
        self.assertFalse(self.call if False else False)

    def test_invalid_access_or_refresh_token_rejected(self):
        for bad in ("", "tiny", "has spaces in token",
                    "token\ninject-header-and-leak-value",None):
            with self.subTest(bad=repr(bad)):
                self.begin=self.preflight.begin(
                    clinic_id="clinic-a",calendar_id=CAL,now=NOW,
                    operator_authorized_upstream=True)
                self.response=SimpleNamespace(
                    token=bad,refresh_token=REFRESH,
                    granted_scopes=[SCOPE],expiry=NOW+timedelta(hours=1))
                with self.assertRaises(PermissionError):
                    self.call()

    def test_no_token_or_code_persisted_to_sqlite(self):
        self.call()
        raw=self.db.read_bytes()
        for secret in (TOKEN,REFRESH,CODE,SECRET):
            self.assertNotIn(secret.encode(),raw)

    def test_client_secret_rejected_for_invalid_inputs(self):
        for bad in (None,"","short","hello world",
                    "newline\nbad","é"*15):
            with self.subTest(value=type(bad)), self.assertRaises(ValueError):
                GoogleWebClientSecret(CLIENT,bad,CALLBACK)
        with self.assertRaises(ValueError):
            GoogleWebClientSecret(CLIENT,SECRET,"http://nexus.invalid/callback")

    def test_malformed_callback_denied_without_sdk(self):
        malformed=[
            urlencode({"state":self.begin.state,"code":CODE})+"&code=duplicate",
            urlencode({"state":self.begin.state,"code":CODE,"scope":
                       "https://www.googleapis.com/auth/calendar"}),
        ]
        for q in malformed:
            with self.subTest(q=q[-15:]),self.assertRaises((ValueError,PermissionError)):
                self.call(raw_callback_query=q)
        self.assertFalse(self.factory_calls)


if __name__=="__main__":
    unittest.main()
