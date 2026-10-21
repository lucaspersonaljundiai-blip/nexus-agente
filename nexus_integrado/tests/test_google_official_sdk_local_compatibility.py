"""Check the real Google OAuth SDK constructs NEXUS's offline PKCE flow.

No fetch_token, no HTTP requests, no OAuth secret and no Google account.
This test pins SDK compatibility; separate tests mock all token exchange.
"""
import base64
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit
import unittest

from google_auth_oauthlib.flow import Flow

READ="https://www.googleapis.com/auth/calendar.events.readonly"
CLIENT="example-123.apps.googleusercontent.com"
CALLBACK="https://nexus.example.invalid/oauth/google/callback"
PKCE="A"*64
STATE="B"*43


class OfficialGoogleSDKLocalCompatibilityTests(unittest.TestCase):
    def test_google_flow_uses_supplied_s256_pkce_and_exact_callback(self):
        config={"web":{
            "client_id":CLIENT,
            "client_secret":"GOCSPX-MOCK-SECRET-ONLY-123",
            "auth_uri":"https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri":"https://oauth2.googleapis.com/token",
            "redirect_uris":[CALLBACK],
        }}
        flow=Flow.from_client_config(
            config,scopes=[READ],state=STATE,
            code_verifier=PKCE,autogenerate_code_verifier=False)
        flow.redirect_uri=CALLBACK
        url,returned_state=flow.authorization_url(
            access_type="offline",include_granted_scopes="false")
        params=parse_qs(urlsplit(url).query)
        expected=base64.urlsafe_b64encode(
            sha256(PKCE.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(returned_state,STATE)
        self.assertEqual(params["redirect_uri"],[CALLBACK])
        self.assertEqual(params["scope"],[READ])
        self.assertEqual(params["code_challenge"],[expected])
        self.assertEqual(params["code_challenge_method"],["S256"])
        self.assertEqual(params["access_type"],["offline"])
        self.assertEqual(params["include_granted_scopes"],["false"])
        self.assertNotIn(PKCE,url)
        self.assertNotIn("GOCSPX-MOCK-SECRET",url)
        self.assertEqual(urlsplit(url).scheme,"https")


if __name__=="__main__":
    unittest.main()
