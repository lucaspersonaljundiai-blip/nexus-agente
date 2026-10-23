"""Offline fixtures only; RSA key generated in memory, no Google/network access."""
import base64
import builtins
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import sys
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_identity import (
    GoogleIdentityVerifier, IdentityIntent, IdentityRejected, VerifiedGoogleIdentity)

try:
    HAS_GOOGLE_AUTH = importlib.util.find_spec('google.auth') is not None
except ModuleNotFoundError:
    HAS_GOOGLE_AUTH = False


def setup_case(case, certificates=None):
    case.now = datetime.now(timezone.utc)
    case.context = OperatorContext('s' * 32, 'operator-fixture', 'clinic-fixture',
        'calendar-fixture', 'subject-fixture', 'c' * 32, case.now + timedelta(minutes=5))
    case.intent = IdentityIntent(case.context, 'n' * 43, case.now + timedelta(minutes=4))
    case.verifier = GoogleIdentityVerifier(client_id='client-fixture',
        certificates=certificates or {'fixture-key': 'CERTIFICATE-PLACEHOLDER-NOT-FOR-CRYPTO'},
        certificates_valid_until=case.now + timedelta(minutes=10),
        allowlist=frozenset({('operator-fixture', 'clinic-fixture', 'calendar-fixture', 'subject-fixture')}))
    case.args = dict(id_token='fixture-not-jwt', access_token='synthetic-access-fixture',
                     intent=case.intent, context=case.context, now=case.now)


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        setup_case(self)

    def rejected(self, **changes):
        imported = []
        original_import = builtins.__import__
        def observed_import(name, *args, **kwargs):
            if name == 'google.auth':
                imported.append(name)
                raise ImportError('Dependency sentinel reached')
            return original_import(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=observed_import):
            with self.assertRaisesRegex(IdentityRejected, '^Google identity verification rejected$') as caught:
                self.verifier.verify(**(self.args | changes))
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(imported, [], 'Guard must reject BEFORE missing dependency can mask it')

    def test_missing_official_dependency_fails_closed(self):
        with patch.dict(sys.modules, {'google': None, 'google.auth': None}):
            with self.assertRaisesRegex(IdentityRejected, '^Google identity verification rejected$'):
                self.verifier.verify(**self.args)

    def test_no_token_and_no_intent_are_rejected(self):
        for field in ('id_token', 'access_token', 'intent', 'context', 'now'):
            with self.subTest(field=field):
                self.rejected(**{field: None})

    def test_foreign_context_rejected_before_library(self):
        for field in ('session_id', 'operator_id', 'clinic_id', 'calendar_id', 'expected_google_account', 'csrf_token'):
            with self.subTest(field=field):
                self.rejected(context=replace(self.context, **{field: 'foreign' * 8}))

    def test_expired_context_intent_or_certificates(self):
        self.rejected(now=self.now + timedelta(minutes=11))
        self.rejected(intent=replace(self.intent, expires_at=self.now))
        self.rejected(context=replace(self.context, expires_at=self.now))
        self.verifier.certificates_valid_until = self.now
        self.rejected()

    def test_nonce_must_be_server_opaque(self):
        for nonce in ('', 'short', 'é' * 40, None):
            self.rejected(intent=replace(self.intent, nonce=nonce))

    def test_no_ambient_configuration_or_implicit_allowlist(self):
        for certificates in ({}, {'keys': []}, {'kid': None}):
            with self.assertRaises(ValueError):
                GoogleIdentityVerifier(client_id='client', certificates=certificates,
                    certificates_valid_until=self.now, allowlist=frozenset())
        with self.assertRaises(ValueError):
            GoogleIdentityVerifier(client_id='client', certificates={'key': 'p' * 40},
                certificates_valid_until=self.now, allowlist=True)

    def test_certificate_bundle_is_copied_and_readonly(self):
        certificates = {'fixture-key': 'CERTIFICATE-PLACEHOLDER-NOT-FOR-CRYPTO'}
        setup_case(self, certificates)
        certificates['fixture-key'] = 'changed'
        self.assertNotEqual(self.verifier.certificates['fixture-key'], 'changed')
        with self.assertRaises(TypeError):
            self.verifier.certificates['fixture-key'] = 'changed'

    def test_secret_repr_redacted(self):
        text = repr(self.intent) + repr(self.context)
        self.assertNotIn(self.intent.nonce, text)
        self.assertNotIn(self.context.expected_google_account, text)


@unittest.skipUnless(HAS_GOOGLE_AUTH, 'Official google-auth absent; signature tests NOT executed')
class SignedFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public = cls.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def setUp(self):
        setup_case(self, {'fixture-key': self.public})
        self.claims = dict(iss='https://accounts.google.com', aud='client-fixture',
            sub='subject-fixture', iat=int(self.now.timestamp())-1,
            exp=int(self.now.timestamp())+120, nonce=self.intent.nonce,
            at_hash=self.b64(hashlib.sha256(self.args['access_token'].encode()).digest()[:16]))

    @staticmethod
    def b64(value):
        return base64.urlsafe_b64encode(value).rstrip(b'=').decode()

    def signed(self, changes=None, header=None, remove=()):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        claims = self.claims | (changes or {})
        for field in remove:
            claims.pop(field, None)
        header = {'alg': 'RS256', 'kid': 'fixture-key', 'typ': 'JWT'} | (header or {})
        parts = [self.b64(json.dumps(x, separators=(',', ':')).encode()) for x in (header, claims)]
        message = '.'.join(parts).encode()
        return message.decode() + '.' + self.b64(self.key.sign(message, padding.PKCS1v15(), hashes.SHA256()))

    def verify(self, token=None, **changes):
        # Neither verifier nor official jwt module may use sockets in these tests.
        with patch('socket.socket', side_effect=AssertionError('Network forbidden')):
            return self.verifier.verify(**(self.args | {'id_token': token or self.signed()} | changes))

    def test_valid_rsa_signature_and_grant_binding(self):
        identity = self.verify()
        self.assertIs(type(identity), VerifiedGoogleIdentity)
        self.assertEqual(identity.subject, 'subject-fixture')
        self.assertFalse(hasattr(identity, 'google_connected'))

    def test_signature_tampering_rejected(self):
        token = self.signed()
        parts = token.split('.')
        sig = bytearray(base64.urlsafe_b64decode(parts[2] + '==')); sig[0] ^= 1
        with self.assertRaises(IdentityRejected):
            self.verify('.'.join(parts[:2]) + '.' + self.b64(sig))

    def test_claim_mismatch_and_types_rejected(self):
        for claim, value in [('iss', 'https://evil.invalid'), ('aud', 'foreign'),
                ('aud', ['client-fixture']), ('azp', 'foreign'), ('sub', 'foreign'),
                ('sub', 123), ('nonce', 'foreign'), ('at_hash', 'foreign'),
                ('exp', int(self.now.timestamp())-1), ('iat', int(self.now.timestamp())+60),
                ('iat', True), ('exp', float('inf')), ('nbf', int(self.now.timestamp())+30)]:
            with self.subTest(claim=claim, value=value), self.assertRaises(IdentityRejected):
                self.verify(self.signed({claim: value}))

    def test_required_claims_cannot_be_omitted(self):
        for claim in ('iss', 'aud', 'sub', 'nonce', 'at_hash', 'iat', 'exp'):
            with self.subTest(claim=claim), self.assertRaises(IdentityRejected):
                self.verify(self.signed(remove=(claim,)))

    def test_header_algorithm_and_key_sources_rejected(self):
        for header in ({'alg': 'none'}, {'alg': 'HS256'}, {'kid': 'foreign'},
                       {'jku': 'https://evil.invalid'}, {'jwk': {}}, {'x5u': 'https://evil.invalid'}, {'crit': []}):
            with self.subTest(header=header), self.assertRaises(IdentityRejected):
                self.verify(self.signed(header=header))

    def test_access_token_swap_rejected(self):
        with self.assertRaises(IdentityRejected):
            self.verify(access_token='another-access-token-fixture')

    def test_email_hd_authuser_are_not_identity(self):
        with self.assertRaises(IdentityRejected):
            self.verify(self.signed({'sub': 'foreign', 'email': 'subject-fixture',
                                     'hd': 'subject-fixture', 'authuser': 'subject-fixture'}))

    def test_allowlist_empty_rejects_signed_valid_token(self):
        self.verifier.allowlist = frozenset()
        with self.assertRaises(IdentityRejected):
            self.verify()

    def test_matching_azp_and_legacy_google_issuer_accepted(self):
        self.verify(self.signed({'azp': 'client-fixture', 'iss': 'accounts.google.com'}))


if __name__ == '__main__':
    unittest.main()
