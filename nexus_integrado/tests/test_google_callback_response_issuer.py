"""Optional exact Google response issuer, synthetic signed identities only.

Primary contracts: accounts.google.com/.well-known/openid-configuration;
Google Calendar API auth scopes and events/delete. Query iss is not JWT proof.
"""
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from nexus_adaptacao.google_oauth_callback_offline import parse_google_callback_query
from nexus_adaptacao.google_oauth_write_exchange import _parse_write_callback,WRITE_SCOPES
import test_google_operator_login as login_fixture
import test_google_operator_identification as identify_fixture
import test_google_oauth_identity_http as readonly_fixture
import test_google_oauth_write_exchange as write_fixture
import test_google_write_enrollment_http as ui_fixture

ISSUER='https://accounts.google.com'
BAD_ISSUERS=('', 'accounts.google.com', 'http://accounts.google.com',
    'https://ACCOUNTS.google.com', 'HTTPS://accounts.google.com',
    ISSUER+'/', ISSUER+'/other', ISSUER+':443', ISSUER+'.evil.invalid',
    'https://accounts.google.com@evil.invalid', ISSUER+' ')


def bad_queries(base):
    return [base+'&'+urlencode({'iss':value}) for value in BAD_ISSUERS]+[
        base+'&iss=https%3A%2F%2Faccounts.google.com&i%73s=https%3A%2F%2Faccounts.google.com',
        base+'&iss=https%253A%252F%252Faccounts.google.com']


class ResponseIssuerParserTests(unittest.TestCase):
    def test_optional_exact_literal_and_encoded_issuer_all_calendar_profiles(self):
        base=urlencode({'state':'s'*43,'code':'synthetic-code-long'})
        for suffix in ('','&iss='+ISSUER,'&iss=https%3A%2F%2Faccounts.google.com',
                       '&i%73s=%68ttps%3a%2f%2faccounts.google.com'):
            for identity in (False,True):
                result=parse_google_callback_query(base+suffix,identity_profile_enabled=identity)
                self.assertTrue(result.received_code)
            result=_parse_write_callback(base+'&'+urlencode({'scope':' '.join(WRITE_SCOPES)})+suffix)
            self.assertTrue(result.received_code)
    def test_wrong_blank_duplicate_and_noncanonical_issuer_rejected(self):
        base=urlencode({'state':'s'*43,'code':'synthetic-code-long'})
        for query in bad_queries(base):
            for parser in (parse_google_callback_query,_parse_write_callback):
                with self.subTest(query=query),self.assertRaises((ValueError,PermissionError)):
                    parser(query)


@unittest.skipUnless(write_fixture.signed.HAS_GOOGLE_AUTH,'Official google-auth required; signatures NOT tested')
class ResponseIssuerSignedFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        login_fixture.GoogleLoginTests.setUpClass()
        readonly_fixture.IdentityHTTPTests.setUpClass()
        write_fixture.WriteExchangeTests.setUpClass()
    def setUp(self):
        self.net=patch('socket.socket',side_effect=AssertionError('No network'))
        self.net.start();self.addCleanup(self.net.stop)
    def test_login_wrong_issuer_never_claims_then_encoded_correct_issuer_succeeds(self):
        f=login_fixture.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups)
        started=f.begin();base=urlencode({'state':started[1],'code':'synthetic-code-long'})
        for query in bad_queries(base):
            with self.assertRaises(login_fixture.LoginRejected):f.finish(started,query=query)
        self.assertEqual([],f.exchange_calls);self.assertEqual({},f.repo.claimed)
        f.finish(started,query=base+'&iss=https%3A%2F%2Faccounts.google.com')
        self.assertEqual(1,len(f.exchange_calls))
    def test_identification_wrong_issuer_never_claims_then_correct_issuer_succeeds(self):
        f=identify_fixture.IdentificationTests();f.setUp();self.addCleanup(f.doCleanups)
        started=f.begin();base=urlencode({'state':started[1],'code':'synthetic-code-long'})
        for query in bad_queries(base):
            with self.assertRaises(identify_fixture.IdentificationRejected):f.finish(started,raw_query=query)
        self.assertEqual([],f.f.exchange_calls);self.assertEqual({},f.store.claimed)
        result=f.finish(started,raw_query=base+'&iss='+ISSUER)
        self.assertEqual(login_fixture.SUBJECT,result.subject)
        self.assertFalse(result.administrator_authorized)
    def test_signed_readonly_http_accepts_issuer_without_widening_scopes(self):
        f=readonly_fixture.IdentityHTTPTests();f.setUp();self.addCleanup(f.doCleanups)
        state=f.begin()
        query=urlencode({'state':state,'code':readonly_fixture.http.CODE,
            'scope':readonly_fixture.http.SCOPE+' openid','iss':ISSUER})
        with patch('google.auth._helpers.utcnow',side_effect=lambda:f.f.now.replace(tzinfo=None)):
            result=f.f.call('/oauth/google/callback','GET',query)
        self.assertEqual(200,result['status']);self.assertEqual(1,len(f.f.vault.calls))
        self.assertFalse(result['body']['google_connected'])
    def test_write_issuer_accepted_but_cannot_replace_signed_subject_proof(self):
        f=write_fixture.WriteExchangeTests();f.setUp();self.addCleanup(f.doCleanups)
        f.query+='&iss=https%3A%2F%2Faccounts.google.com'
        self.assertEqual(f.ctx.expected_google_account,f.exchange().google_account)
        f.claimed=False;f.changes={'sub':'foreign'}
        f.denied();self.assertEqual(2,len(f.fetches))
    def test_write_ui_discloses_google_scope_breadth_and_separate_nexus_policy(self):
        f=ui_fixture.WriteHTTPTests();f.setUp();self.addCleanup(f.doCleanups)
        text=f.call()['raw'].decode()
        for phrase in ('ler, criar, alterar e excluir','todas as suas agendas',
                       'não se limita à agenda vinculada','criação controlada',
                       'aprovação separada','não consulta nem altera eventos'):
            self.assertIn(phrase,text)
        self.assertEqual([],f.f.fetches)


if __name__=='__main__':unittest.main()
