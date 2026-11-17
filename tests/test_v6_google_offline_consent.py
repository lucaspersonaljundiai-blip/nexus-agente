from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, parse_qs
import unittest
from nexus_integrado.nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight


class OfflineConsentTests(unittest.TestCase):
    def test_reconsent_keeps_readonly_scope_state_and_pkce(self):
        with TemporaryDirectory() as tmp:
            for oidc in (False, True):
                p = GoogleOAuthReadOnlyPreflight(
                    tmp + '/state.db', client_id='123-test.apps.googleusercontent.com',
                    redirect_uri='https://example.com/oauth/google/callback',
                    allowed_calendars_by_clinic={'clinic-ci': ('test-calendar',)},
                    identity_profile_enabled=oidc)
                start = p.begin(clinic_id='clinic-ci', calendar_id='test-calendar',
                                now=datetime.now(timezone.utc),
                                operator_authorized_upstream=True)
                url = urlsplit(start.authorization_url)
                q = parse_qs(url.query)
                self.assertEqual(url.netloc, 'accounts.google.com')
                self.assertEqual(q['prompt'], ['consent'])
                self.assertEqual(q['access_type'], ['offline'])
                self.assertEqual(q['include_granted_scopes'], ['false'])
                self.assertEqual(q['state'], [start.state])
                self.assertEqual(q['code_challenge_method'], ['S256'])
                scopes = set(q['scope'][0].split())
                self.assertEqual(scopes, {'https://www.googleapis.com/auth/calendar.events.readonly'} | ({'openid'} if oidc else set()))
                self.assertEqual('nonce' in q, oidc)
                self.assertEqual(start.provider_requests_made, 0)


if __name__ == '__main__':
    unittest.main()
