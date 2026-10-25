"""Offline I2 contracts: RFC8032 fixture, fake GitHub and loopback-only HTTP."""
import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from analyst.operational import repository_read as read, repository_client as client
from analyst.operational import identity_admin as identity, identity_issuer as issuer_module
from analyst.operational import identity_server as server, identity_launcher as launcher
from analyst.operational import identity_transport as transport
from analyst.operational.github_bridge import GitHubHTTP, MAX_RESPONSE
from analyst.operational.runtime import canonical
from analyst.operational.test_github_bridge import TEST_SEED, TEST_PUBLIC


class RepositoryReadTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.from_private_bytes(TEST_SEED)
        self.header = Mock(return_value='Bearer PUBLIC-FIXTURE')
        self.trust = identity.Trust(read.AUDIENCE,'fixture-user',42,TEST_PUBLIC)
        self.app = read.RepositoryReadAdmin(enabled=True,trust=self.trust,
            authorization_header=self.header,capability_kind='github_user',clock=lambda:1000)
        self.auth = dict(operation=read.OPERATION,audience=read.AUDIENCE,
            account_login='fixture-user',account_id=42,authorization_id='repo-read-1',
            issued_at=1000,expires_at=1060,**read.BINDING)
        self.objects = [dict(login='fixture-user',id=42),
            dict(id=read.REPOSITORY_ID,full_name=read.REPOSITORY,private=True,url=read.REPO_URL),
            dict(id=read.ISSUE_ID,number=read.ISSUE_NUMBER,url=read.ISSUE_URL,
                 repository_url=read.REPO_URL,body='PRIVATE-CONTENT-SENTINEL')]
        self.calls = []

    def envelope(self, auth=None, domain=read.DOMAIN):
        auth = self.auth if auth is None else auth
        return canonical(dict(authorization=auth,
            signature_hex=self.key.sign(domain+canonical(auth).encode()).hex())).encode()

    def fake_http(self, http, method, url, body, **options):
        self.assertEqual((method,body),('GET',None))
        self.assertEqual(options,dict(timeout=5,max_bytes=MAX_RESPONSE))
        self.assertFalse(http.managed_proxy)
        self.assertEqual(http.authorization_header(),'Bearer PUBLIC-FIXTURE')
        self.calls.append(url)
        value = self.objects[len(self.calls)-1]
        if isinstance(value,BaseException):
            raise value
        return 200,value if type(value) is bytes else json.dumps(value).encode()

    def invoke(self, payload=None, app=None, path=read.PATH):
        raw = self.envelope() if payload is None else payload
        env = dict(PATH_INFO=path,REQUEST_METHOD='POST',CONTENT_TYPE='application/json',
                   CONTENT_LENGTH=str(len(raw)),QUERY_STRING='',**{'wsgi.input':io.BytesIO(raw)})
        codes=[]
        result=json.loads(b''.join((app or self.app)(env,lambda s,h:codes.append(s))))
        self.assertNotIn('PRIVATE-CONTENT-SENTINEL',str(result))
        self.assertNotIn('PUBLIC-FIXTURE',str(result))
        return codes[0],result

    def test_default_off_and_wrong_audience_never_create_keys_or_read(self):
        with patch.object(issuer_module,'_new_private_key') as key, patch.object(GitHubHTTP,'request') as http:
            self.assertEqual(read.run_once(),{'status':'disabled'})
            self.assertEqual(self.invoke(app=read.RepositoryReadAdmin())[0],'503 Service Unavailable')
            with self.assertRaises(issuer_module.IssuerError):
                client.RepositoryReadIssuer()
            with self.assertRaises(issuer_module.IssuerError):
                client.RepositoryReadIssuer(enabled=True,audience='wrong',account_login='fixture-user',account_id=42)
            key.assert_not_called(); http.assert_not_called(); self.header.assert_not_called()

    def test_three_fixed_reads_same_capability_cache_conflict_and_one_attempt(self):
        with patch.object(GitHubHTTP,'request',autospec=True,side_effect=self.fake_http):
            self.assertEqual(self.invoke()[1],read.VERIFIED)
            self.assertEqual(self.calls,['https://api.github.com/user',read.REPO_URL,read.ISSUE_URL])
            self.header.assert_called_once()
            self.assertEqual(self.invoke()[1],read.VERIFIED)
            self.assertEqual(self.invoke(self.envelope(self.auth|{'expires_at':1059}))[0],'409 Conflict')
            self.assertEqual(self.invoke(self.envelope(self.auth|{'authorization_id':'new'}))[0],'429 Too Many Requests')
            self.assertEqual(len(self.calls),3)

    def test_signature_binding_expiry_and_domain_rejected_before_capability(self):
        with patch.object(GitHubHTTP,'request') as http:
            for changed in ({'repository':'other/repo'},{'repository_id':True},{'issue_id':1},
                            {'issue_number':129},{'operation':'github_identity_read'},
                            {'audience':'other'},{'expires_at':1000},{'expires_at':1061}):
                with self.subTest(changed=changed):
                    self.assertEqual(self.invoke(self.envelope(self.auth|changed))[0],'403 Forbidden')
            self.assertEqual(self.invoke(self.envelope(domain=identity.DOMAIN))[0],'403 Forbidden')
            self.assertEqual(self.invoke(path=identity.PATH)[0],'404 Not Found')
            http.assert_not_called(); self.header.assert_not_called()

    def test_mismatch_stops_before_next_read_and_private_content_is_absent(self):
        for index,change in [(0,{'id':True}),(0,{'login':'other'}),(1,{'id':1}),
                             (1,{'private':False}),(1,{'url':'https://evil.invalid/'}),
                             (2,{'id':1}),(2,{'number':True}),(2,{'pull_request':{}}),
                             (2,{'repository_url':'https://evil.invalid/'})]:
            with self.subTest(index=index,change=change):
                original=self.objects[index]
                self.objects[index]=original|change
                self.calls=[]
                with patch.object(GitHubHTTP,'request',autospec=True,side_effect=self.fake_http):
                    result=read.run_once(enabled=True,authorization_header=self.header,
                                         expected_login='fixture-user',expected_id=42)
                self.assertEqual(result['status'],'unverified')
                self.assertEqual(len(self.calls),index+1)
                self.assertFalse(result[read.FLAGS[index]])
                self.objects[index]=original

    def test_error_redirect_duplicate_and_oversize_are_sanitized_and_cached(self):
        for value in (urllib.error.HTTPError('https://private.invalid',404,'SECRET',{},None),
                      urllib.error.HTTPError('https://private.invalid',302,'SECRET',{},None),
                      b'{"id":42,"id":42,"login":"fixture-user"}',b'x'*(MAX_RESPONSE+1)):
            self.calls=[]; self.objects[0]=value
            app=read.RepositoryReadAdmin(enabled=True,trust=self.trust,authorization_header=self.header,
                capability_kind='github_user',clock=lambda:1000)
            with patch.object(GitHubHTTP,'request',autospec=True,side_effect=self.fake_http):
                result=self.invoke(app=app)[1]
                self.assertEqual(result['status'],'unverified')
                self.assertEqual(self.invoke(app=app)[1],result)
                self.assertEqual(len(self.calls),1)
                self.assertNotIn('SECRET',str(result))

    def test_external_issuer_interoperates_and_is_consumed(self):
        with patch.object(issuer_module,'_new_private_key',return_value=self.key), \
             patch.object(issuer_module.time,'time',return_value=1000):
            issuer=client.RepositoryReadIssuer(enabled=True,audience=read.AUDIENCE,
                                              account_login='fixture-user',account_id=42)
            raw=issuer.issue(authorization_id='repo-read-1')
            self.assertTrue(client.valid_envelope(raw))
            self.assertFalse(transport._valid_envelope(raw))
            with patch.object(GitHubHTTP,'request',autospec=True,side_effect=self.fake_http):
                self.assertEqual(self.invoke(raw)[1],read.VERIFIED)
            with self.assertRaises(issuer_module.IssuerError):
                issuer.issue(authorization_id='again')

    def test_client_fixed_destination_limits_and_strict_output(self):
        response=Mock(status=200)
        response.read.return_value=json.dumps(read.VERIFIED).encode()
        response.__enter__=Mock(return_value=response); response.__exit__=Mock()
        opener=Mock(); opener.open.return_value=response
        with patch.object(client.urllib.request,'build_opener',return_value=opener):
            self.assertEqual(client._request('submit',self.envelope()),read.VERIFIED)
            request=opener.open.call_args.args[0]
            self.assertEqual(request.full_url,transport.BASE+read.PATH)
            self.assertEqual(request.method,'POST')
            self.assertNotIn('Authorization',request.headers)
            response.read.assert_called_once_with(4097)
            response.read.return_value=json.dumps(read.VERIFIED|{'body':'PRIVATE'}).encode()
            self.assertEqual(client._request('submit',self.envelope()),{'status':'invalid_response'})
            opener.reset_mock()
            self.assertEqual(client._request('submit',self.envelope(self.auth|{'issue_id':1})),{'status':'request_rejected'})
            opener.open.assert_not_called()

    def test_client_child_deadline_no_retry_and_health_failure_closes_issuer(self):
        fake=Mock(returncode=0,stdout=json.dumps(read.VERIFIED).encode())
        with patch.object(transport.subprocess,'run',return_value=fake) as run:
            wire=client.RepositoryHTTPS(enabled=True)
            self.assertEqual(wire.submit(self.envelope()),read.VERIFIED)
            self.assertEqual(run.call_args.kwargs['timeout'],30)
            self.assertEqual(run.call_args.args[0][-3:],['analyst.operational.repository_client','--child','submit'])
            self.assertEqual(wire.submit(self.envelope()),{'status':'transport_unavailable'})
            run.assert_called_once()
        issuer=Mock(); wire=Mock(); wire.health.return_value={'status':'not_ready'}
        self.assertEqual(transport.run_once(issuer,wire,authorization_id='test'),{'status':'not_ready'})
        issuer.issue.assert_not_called(); wire.submit.assert_not_called(); issuer.close.assert_called_once()
        self.assertIsNone(client.clean_result(read.VERIFIED|{'issue_matches':False}))
        self.assertIsNone(client.clean_result(read.VERIFIED|{'account_matches':1}))

    def test_host_policy_pipe_server_and_launcher_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=Path(directory)/'public.json'
            policy.write_text(json.dumps(dict(audience=read.AUDIENCE,account_login='fixture-user',
                account_id=42,public_key_hex=TEST_PUBLIC.hex(),capability_kind='github_user')))
            fd,write_fd=os.pipe(); os.write(write_fd,b'Bearer PUBLIC-FIXTURE'); os.close(write_fd)
            app=server.host_application(enabled=True,policy_path=policy,auth_fd=fd,repository_read=True)
            self.assertIsInstance(app,read.RepositoryReadAdmin); self.assertTrue(app.active)
            app.clock=lambda:1000
            httpd=server.make_server(0,host='127.0.0.1',app=app)
            thread=threading.Thread(target=httpd.serve_forever,kwargs={'poll_interval':.01}); thread.start()
            try:
                with patch.object(GitHubHTTP,'request',autospec=True,side_effect=self.fake_http):
                    connection=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=2)
                    connection.request('POST',read.PATH,body=self.envelope(),headers={'Content-Type':'application/json'})
                    response=connection.getresponse()
                    self.assertEqual(response.status,200); self.assertEqual(json.loads(response.read()),read.VERIFIED)
                    connection.close()
            finally:
                httpd.shutdown(); httpd.server_close(); thread.join(2)
            secret=Path(directory)/'fixture'; secret.write_text('Bearer PUBLIC-FIXTURE')
            with patch.object(launcher.subprocess,'Popen',return_value=Mock(wait=lambda **kw:0)) as spawn:
                self.assertEqual(launcher.launch(enabled=True,policy_path=policy,secret_file=secret,
                                                repository_read=True),0)
                self.assertIn('--repository-read',spawn.call_args.args[0])
                self.assertNotIn('PUBLIC-FIXTURE',str(spawn.call_args))
            policy.write_text('{}')
            with patch.object(server,'read_auth_pipe') as secret_read:
                self.assertFalse(server.host_application(enabled=True,policy_path=policy,auth_fd=99,repository_read=True).active)
                secret_read.assert_not_called()


if __name__ == '__main__':
    unittest.main()
