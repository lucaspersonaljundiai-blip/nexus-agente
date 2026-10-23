"""Offline construction tests only; every identity/secret/certificate is a fixture."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
import json
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao.google_oauth_composition import (
    OAuthCompositionRejected, application, build_disabled_backend,
    preparation_status,
)
from nexus_adaptacao.google_oauth_backend_http import GoogleOAuthBackend
from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage

NOW = datetime(2026,10,23,14,tzinfo=timezone.utc)
ORIGIN = 'https://oauth-fixture.example.invalid'
CLIENT = 'synthetic.apps.googleusercontent.com'
CALENDAR = 'calendar@example.invalid'
BINDING = ('operator-fixture','clinic-fixture',CALENDAR,'subject-fixture')


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.key_provider = Mock()
        self.load_session = Mock(side_effect=AssertionError('must not resolve login'))
        self.connect = Mock(side_effect=AssertionError('must not connect database'))
        self.flow = Mock(side_effect=AssertionError('must not call Google'))
        self.clock = Mock(return_value=NOW)
        self.client = GoogleWebClientSecret(CLIENT, 'synthetic-secret-only',
                                           ORIGIN+'/oauth/google/callback')
        self.resolver = GoogleOAuthOperatorSessionResolver(origin=ORIGIN,
            load_session_by_digest=self.load_session, clock=self.clock)
        self.verifier = self.identity()
        self.kwargs = dict(client=self.client, operator_resolver=self.resolver,
            identity_verifier=self.verifier,
            allowed_calendars_by_clinic={'clinic-fixture':(CALENDAR,)},
            connect=self.connect, cipher=EnvelopeCipher(self.key_provider),
            index_key=b'i'*32, flow_factory=self.flow, clock=self.clock)

    def identity(self, **changes):
        args = dict(client_id=CLIENT, certificates={'fixture-kid':'fixture-not-a-live-certificate'*3},
            certificates_valid_until=NOW+timedelta(minutes=10),
            allowlist=frozenset({BINDING}))
        args.update(changes)
        return GoogleIdentityVerifier(**args)

    def no_effects(self):
        self.connect.assert_not_called()
        self.flow.assert_not_called()
        self.load_session.assert_not_called()
        self.assertEqual([], self.key_provider.mock_calls)

    def build(self, **changes):
        args = dict(self.kwargs, **changes)
        with patch('sqlite3.connect', side_effect=AssertionError('SQLite forbidden')):
            return build_disabled_backend(**args)

    def reject(self, **changes):
        with self.assertRaises(OAuthCompositionRejected) as got:
            self.build(**changes)
        self.assertEqual('OAuth composition unavailable',str(got.exception))
        self.assertIsNone(got.exception.__cause__)
        self.no_effects()

    def call(self, app, env):
        result={}
        def start(status,headers):result.update(status=status,headers=dict(headers))
        result['body']=json.loads(b''.join(app(env,start)))
        return result

    def test_constructs_one_pg_store_for_all_state_and_vault(self):
        backend=self.build()
        self.assertIs(type(backend),GoogleOAuthBackend)
        self.assertIs(type(backend.vault),PostgresOAuthStorage)
        self.assertIs(backend.vault,backend.intents)
        self.assertIs(backend.vault,backend.preflight._state_store)
        self.assertIsNone(backend.preflight.path)
        self.assertTrue(backend.identity_profile_enabled)
        self.assertTrue(backend.vault.identity_profile_enabled)
        self.assertTrue(backend.preflight.identity_profile_enabled)
        self.assertFalse(backend.enabled)
        self.no_effects()

    def test_every_route_stays_503_without_side_effects(self):
        backend=self.build()
        for path in ('/oauth/google/start','/oauth/google/callback','/oauth/google/status','/healthz'):
            result=self.call(backend,{'PATH_INFO':path,'REQUEST_METHOD':'GET',
                'QUERY_STRING':'code=synthetic-sensitive&state=synthetic-sensitive'})
            self.assertTrue(result['status'].startswith('503'))
            self.assertFalse(result['body']['google_connected'])
            self.assertNotIn('synthetic-sensitive',str(result))
        self.no_effects()

    def test_default_application_stays_503_without_configuration(self):
        result=self.call(application,{})
        self.assertTrue(result['status'].startswith('503'))
        self.assertFalse(result['body']['production_ready'])
        self.no_effects()

    def test_no_activation_parameter_is_accepted(self):
        with self.assertRaises(TypeError):self.build(exchange_enabled=True)
        self.no_effects()

    def test_identity_client_mismatch_rejected(self):
        self.reject(identity_verifier=self.identity(client_id='other.apps.googleusercontent.com'))

    def test_operator_origin_mismatch_rejected(self):
        other=GoogleOAuthOperatorSessionResolver(origin='https://other.example.invalid',
            load_session_by_digest=self.load_session,clock=self.clock)
        self.reject(operator_resolver=other)

    def test_empty_subject_allowlist_rejected(self):
        self.reject(identity_verifier=self.identity(allowlist=frozenset()))

    def test_foreign_clinic_and_calendar_binding_rejected(self):
        for row in (('op','foreign',CALENDAR,'sub'),('op','clinic-fixture','other','sub')):
            self.reject(identity_verifier=self.identity(allowlist=frozenset({row})))

    def test_calendar_without_subject_binding_rejected(self):
        self.reject(allowed_calendars_by_clinic={'clinic-fixture':(CALENDAR,'extra@example.invalid')})

    def test_expired_certificates_rejected_at_exact_boundary(self):
        self.reject(identity_verifier=self.identity(certificates_valid_until=NOW))

    def test_bad_clock_rejected_and_redacted(self):
        for value in (None,NOW.replace(tzinfo=None),'secret'):
            self.reject(clock=lambda:value)
        self.reject(clock=Mock(side_effect=RuntimeError('sensitive internals')))

    def test_plain_callable_is_not_human_session_adapter(self):
        self.reject(operator_resolver=lambda environ: 'fake-human')

    def test_invalid_dependencies_and_index_key_rejected(self):
        for field in ('client','identity_verifier','cipher','connect','flow_factory','clock'):
            self.reject(**{field:None})
        self.reject(index_key=b'short')

    def test_invalid_calendar_configuration_rejected(self):
        for calendars in ({},{'clinic-fixture':('primary',)},None):
            self.reject(allowed_calendars_by_clinic=calendars)

    def test_callback_reserved_route_rejected(self):
        self.reject(client=replace(self.client,redirect_uri=ORIGIN+'/oauth/google/start'))

    def test_diagnostic_is_fixed_sanitized_and_cannot_mutate_next_call(self):
        report=preparation_status()
        self.assertFalse(report['human_login_verified'])
        self.assertFalse(report['google_connected'])
        self.assertFalse(report['exchange_enabled'])
        self.assertFalse(report['production_ready'])
        self.assertEqual(6,len(report['pending_gates']))
        self.assertNotIn('synthetic-secret-only',str(report))
        self.assertNotIn(ORIGIN,str(report))
        report['pending_gates'].clear()
        self.assertEqual(6,len(preparation_status()['pending_gates']))
        self.no_effects()


if __name__=='__main__':unittest.main()
