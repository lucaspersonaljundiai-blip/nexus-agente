"""Transport-only tests: no real network, keys or deployed endpoint."""
import io
import json
import subprocess
import sys
import unittest
import urllib.error
from unittest.mock import Mock, patch

from analyst.operational import identity_transport as transport


def fixture():
    return json.dumps({'authorization':dict(operation='github_identity_read',
        audience=transport.AUDIENCE, account_login='fixture-user', account_id=42,
        authorization_id='fixture', issued_at=1000, expires_at=1060),
        'signature_hex':'00'*64}).encode()  # Deliberately NOT a valid signature.


def response(raw, status=200):
    item = Mock(status=status)
    item.read.return_value = raw
    item.__enter__ = Mock(return_value=item)
    item.__exit__ = Mock(return_value=False)
    return item


class TransportTests(unittest.TestCase):
    def test_default_off_and_invalid_payload_no_process(self):
        with patch.object(transport.subprocess,'run') as run:
            self.assertEqual(transport.IdentityHTTPS().health()['status'],'transport_unavailable')
            client = transport.IdentityHTTPS(enabled=True)
            self.assertEqual(client.submit(b'{}')['status'],'request_rejected')
            self.assertEqual(client.submit(fixture())['status'],'transport_unavailable')
            run.assert_not_called()

    def test_fixed_destinations_tls_context_and_response_limits(self):
        opener = Mock()
        with patch.object(transport.urllib.request,'build_opener',return_value=opener) as build:
            opener.open.return_value = response(b'OK')
            self.assertEqual(transport._request('health',b''),{'status':'not_ready'})
            opener.open.return_value = response(b'{"status":"ok"}')
            self.assertEqual(transport._request('health',b''),{'status':'ready'})
            request = opener.open.call_args.args[0]
            self.assertEqual((request.full_url,request.method),(transport.BASE+'/health','GET'))
            opener.open.return_value = response(b'{"status":"verified","http_status":200,"account_matches":true}')
            self.assertEqual(transport._request('submit',fixture())['status'],'verified')
            request = opener.open.call_args.args[0]
            self.assertEqual((request.full_url,request.method),(transport.BASE+'/admin/github-identity-read','POST'))
            self.assertNotIn('Authorization',dict(request.header_items()))
            self.assertEqual(request.data,fixture())
            tls = build.call_args.args[1]._context
            self.assertTrue(tls.check_hostname)
            self.assertEqual(tls.verify_mode,transport.ssl.CERT_REQUIRED)
            opener.open.return_value.read.assert_called_once_with(transport.LIMIT+1)
            opener.open.return_value = response(b'x'*(transport.LIMIT+1))
            self.assertEqual(transport._request('submit',fixture())['status'],'invalid_response')

    def test_redirect_failure_and_untrusted_response_are_sanitized_without_retry(self):
        opener = Mock()
        with patch.object(transport.urllib.request,'build_opener',return_value=opener):
            opener.open.side_effect = urllib.error.HTTPError(transport.BASE,302,'HIDDEN',{},io.BytesIO(b'HIDDEN'))
            self.assertEqual(transport._request('submit',fixture()),{'status':'http_rejected','http_status':302})
            opener.open.assert_called_once()
            self.assertIsNone(transport.NoRedirect().redirect_request(None,None,302,'x',{},'https://other'))
            opener.open.side_effect = RuntimeError('HIDDEN')
            self.assertEqual(transport._request('submit',fixture()),{'status':'outcome_unknown'})
            opener.open.side_effect = None
            opener.open.return_value = response(b'{"status":"verified","http_status":200,"account_matches":true,"secret":"HIDDEN"}')
            self.assertEqual(transport._request('submit',fixture()),{'status':'unverified'})

    def test_deadline_pipe_minimal_route_env_and_single_attempt(self):
        client = transport.IdentityHTTPS(enabled=True)
        with patch.dict(transport.os.environ,{'HTTPS_PROXY':'http://public-fixture-proxy:8080',
                    'NO_PROXY':'localhost','UNRELATED_SECRET':'DO-NOT-PASS'},clear=True), \
                patch.object(transport.subprocess,'run',side_effect=subprocess.TimeoutExpired('child',20)) as run:
            self.assertEqual(client.submit(fixture()),{'status':'outcome_unknown'})
            self.assertEqual(client.submit(fixture()),{'status':'transport_unavailable'})
            run.assert_called_once()
            args,kwargs = run.call_args
            self.assertNotIn(fixture().decode(),str(args))
            self.assertEqual(kwargs['input'],fixture())
            self.assertEqual(kwargs['timeout'],20)
            self.assertEqual(kwargs['stderr'],subprocess.DEVNULL)
            self.assertTrue(kwargs['close_fds'])
            self.assertEqual(kwargs['env'],{'HTTPS_PROXY':'http://public-fixture-proxy:8080',
                'NO_PROXY':'localhost','PYTHONDONTWRITEBYTECODE':'1'})

    def test_flow_checks_health_before_emission_and_always_closes(self):
        signer,client = Mock(),Mock()
        client.health.return_value = {'status':'not_ready'}
        self.assertEqual(transport.run_once(signer,client,authorization_id='id'),{'status':'not_ready'})
        signer.issue.assert_not_called()
        signer.close.assert_called_once()
        signer.reset_mock()
        order=[]
        client.health.side_effect=lambda:order.append('health') or {'status':'ready'}
        signer.issue.side_effect=lambda **kw:order.append('issue') or fixture()
        client.submit.side_effect=lambda body:order.append('submit') or {'status':'outcome_unknown'}
        self.assertEqual(transport.run_once(signer,client,authorization_id='id'),{'status':'outcome_unknown'})
        self.assertEqual(order,['health','issue','submit'])
        signer.close.assert_called_once()

    def test_real_child_rejects_invalid_envelope_without_network(self):
        # Exercise the actual fresh interpreter/pipe/EOF/module path. Invalid
        # input is rejected before opener creation, so no endpoint is contacted.
        result=subprocess.run([sys.executable,'-B','-m','analyst.operational.identity_transport',
            '--child','submit'],input=b'{}',capture_output=True,timeout=5,check=True)
        self.assertEqual(json.loads(result.stdout),{'status':'request_rejected'})
        self.assertEqual(result.stderr,b'')

    def test_disabled_admin_health_is_compatible_but_never_authenticated(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from analyst.operational import identity_issuer, identity_admin
        from analyst.operational.github_bridge import GitHubHTTP
        seed=bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
        app=identity_admin.IdentityAdmin(enabled=False)
        observed=[]
        def http(request,timeout):
            raw=request.data or b''
            env=dict(PATH_INFO=request.full_url.removeprefix(transport.BASE),
                REQUEST_METHOD=request.method,CONTENT_TYPE='application/json',
                CONTENT_LENGTH=str(len(raw)),QUERY_STRING='',**{'wsgi.input':io.BytesIO(raw)})
            status=[]
            body=b''.join(app(env,lambda code,headers:status.append(int(code.split()[0]))))
            observed.append((request.method,status[0],json.loads(body)))
            if status[0] >= 400:
                raise urllib.error.HTTPError(request.full_url,status[0],'fixture',{},io.BytesIO(body))
            return response(body,status[0])
        def child(args,**kwargs):
            result=transport._request(args[-1],kwargs['input'])
            return subprocess.CompletedProcess(args,0,stdout=json.dumps(result).encode())
        opener=Mock()
        opener.open.side_effect=http
        with patch.object(identity_issuer,'_new_private_key',return_value=Ed25519PrivateKey.from_private_bytes(seed)), \
                patch.object(transport.urllib.request,'build_opener',return_value=opener), \
                patch.object(transport.subprocess,'run',side_effect=child), \
                patch.object(GitHubHTTP,'request') as github:
            signer=identity_issuer.IdentityReadIssuer(enabled=True,audience=transport.AUDIENCE,
                account_login='fixture-user',account_id=42)
            client=transport.IdentityHTTPS(enabled=True)
            self.assertEqual(transport.run_once(signer,client,authorization_id='disabled-case'),
                {'status':'http_rejected','http_status':503})
            self.assertEqual(observed,[('GET',200,{'status':'ok'}),('POST',503,{'status':'disabled'})])
            github.assert_not_called()
            with self.assertRaises(identity_issuer.IssuerError):
                signer.issue(authorization_id='second')
            self.assertEqual(client.submit(fixture()),{'status':'transport_unavailable'})
            self.assertEqual(transport.run_once(signer,client,authorization_id='again'),{'status':'not_ready'})
            self.assertEqual(opener.open.call_count,2)
            github.assert_not_called()

    def test_public_fixture_issuer_transport_admin_composition(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from analyst.operational import identity_issuer, identity_admin
        from analyst.operational.github_bridge import GitHubHTTP
        seed=bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
        public=bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')
        app=identity_admin.IdentityAdmin(enabled=True,trust=identity_admin.Trust(
            transport.AUDIENCE,'fixture-user',42,public),capability_kind='github_user',
            authorization_header=lambda:'Bearer PUBLIC-FIXTURE')
        def http(request,timeout):
            raw=request.data or b''
            env=dict(PATH_INFO=request.full_url.removeprefix(transport.BASE),
                REQUEST_METHOD=request.method,CONTENT_TYPE='application/json',
                CONTENT_LENGTH=str(len(raw)),QUERY_STRING='',**{'wsgi.input':io.BytesIO(raw)})
            status=[]
            body=b''.join(app(env,lambda code,headers:status.append(int(code.split()[0]))))
            return response(body,status[0])
        def child(args,**kwargs):
            result=transport._request(args[-1],kwargs['input'])
            return subprocess.CompletedProcess(args,0,stdout=json.dumps(result).encode())
        opener=Mock()
        opener.open.side_effect=http
        with patch.object(identity_issuer,'_new_private_key',return_value=Ed25519PrivateKey.from_private_bytes(seed)), \
                patch.object(transport.urllib.request,'build_opener',return_value=opener), \
                patch.object(transport.subprocess,'run',side_effect=child), \
                patch.object(GitHubHTTP,'request',return_value=(200,b'{"login":"fixture-user","id":42}')) as github:
            signer=identity_issuer.IdentityReadIssuer(enabled=True,audience=transport.AUDIENCE,
                account_login='fixture-user',account_id=42)
            self.assertEqual(transport.run_once(signer,transport.IdentityHTTPS(enabled=True),
                authorization_id='composition'),{'status':'verified','http_status':200,'account_matches':True})
            github.assert_called_once()
            self.assertEqual([c.args[0].method for c in opener.open.call_args_list],['GET','POST'])
            with self.assertRaises(identity_issuer.IssuerError):
                signer.issue(authorization_id='second')


if __name__ == '__main__':
    unittest.main()
