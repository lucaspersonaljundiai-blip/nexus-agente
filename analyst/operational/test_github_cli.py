"""Offline CLI and real HTTP-client composition; public fixtures, no sockets."""
import base64
from contextlib import redirect_stdout
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from analyst.command_contract import AnalystCommand
from analyst.operational import github_cli as cli, github_bridge as bridge, runtime
from analyst.operational.storage import Store, initialize
from analyst.operational.test_github_bridge import FakeHTTP, TEST_PUBLIC, TEST_SEED
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER, policy_task

PUBLIC_HEADER = b'Bearer PUBLIC-OFFLINE-FIXTURE'


class Response:
    def __init__(self, status, raw):
        self.status, self.raw = status, raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, limit):
        assert limit == bridge.MAX_RESPONSE + 1
        return self.raw[:limit]


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root/'local.sqlite'
        initialize(self.db)
        self.policy = self.write('policy.json', dict(repository='fixture/repository',
            issue_number=128, issuer='test-host-authority', publication_actor_id=99,
            public_key_hex=TEST_PUBLIC.hex()))
        now = int(time.time())
        self.command = AnalystCommand('cli-1','cli-correlation',ANALYST,WORKER,
                                       policy_task('cli-1'),now,now+120)
        self.command_path = self.write('command.json', asdict(self.command))
        prepared = cli.prepare(cli.load_policy(self.policy), self.command, 11)
        self.auth = self.write('authorization.json', prepared['authorization'])
        # RFC8032 public fixture seed, never deployment material.
        signature = Ed25519PrivateKey.from_private_bytes(TEST_SEED).sign(
            base64.b64decode(prepared['signing_bytes_base64']))
        self.signature = self.root/'signature.hex'
        self.signature.write_text(signature.hex())
        self.http = FakeHTTP(dict(id=11, body=runtime.canonical(asdict(self.command)),
            issue_url=bridge.API+'/repos/fixture/repository/issues/128', user={'id':99}))
        self.calls = []
        self.actor = 99

    def write(self, name, value):
        path = self.root/name
        path.write_text(json.dumps(value))
        return path

    def open(self, request, *, timeout):
        self.assertEqual(timeout, 5)
        self.assertEqual(request.get_header('Authorization'), PUBLIC_HEADER.decode())
        self.calls.append((request.method, request.full_url))
        if request.full_url == bridge.API+'/user':
            return Response(200, json.dumps({'id':self.actor}).encode())
        code, raw = self.http.request(request.method,request.full_url,request.data,
                                     timeout=timeout,max_bytes=bridge.MAX_RESPONSE)
        return Response(code, raw)

    def build(self, *handlers):
        self.assertEqual(handlers[0].proxies, {})
        self.assertIsNone(handlers[1].redirect_request(None,None,None,None,None,None))
        return self

    def invoke(self, action='run-once'):
        read_fd, write_fd = os.pipe()
        os.write(write_fd, PUBLIC_HEADER)
        os.close(write_fd)
        args = [action,'--enable','--policy',str(self.policy),'--db',str(self.db),
                '--comment-id','11','--auth-fd',str(read_fd)]
        if action == 'run-once':
            args += ['--authorization',str(self.auth),'--signature-hex',str(self.signature)]
        out = io.StringIO()
        with redirect_stdout(out), patch.object(bridge.urllib.request,'build_opener',self.build):
            result = cli.main(args)
        with self.assertRaises(OSError):
            os.fstat(read_fd)
        self.assertNotIn(PUBLIC_HEADER.decode(),out.getvalue())
        return result, json.loads(out.getvalue())

    def test_default_off_and_sanitized_errors(self):
        for action in ('run-once','reconcile'):
            out = io.StringIO()
            with redirect_stdout(out), patch.object(cli,'read_auth_pipe') as read:
                self.assertEqual(cli.main([action]),0)
                self.assertEqual(json.loads(out.getvalue()),{'status':'disabled'})
                read.assert_not_called()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(['run-once','--unknown=PRIVATE-SENTINEL']),1)
        self.assertNotIn('PRIVATE-SENTINEL',out.getvalue())

    def test_prepare_public_bytes_without_transport_or_signer(self):
        out = io.StringIO()
        with redirect_stdout(out), patch.object(bridge.urllib.request,'build_opener') as opener:
            self.assertEqual(cli.main(['prepare','--policy',str(self.policy),
                '--command',str(self.command_path),'--comment-id','11']),0)
            opener.assert_not_called()
        result = json.loads(out.getvalue())
        self.assertEqual(base64.b64decode(result['signing_bytes_base64']),
                         bridge.DOMAIN+runtime.canonical(result['authorization']).encode())

    def test_cli_real_http_client_runtime_and_readonly_reconcile(self):
        code, result = self.invoke()
        self.assertEqual((code,result['status']),(0,'publication_confirmed'))
        first = runtime.status(Store(self.db),'cli-1')
        self.assertTrue(first['analyst_ack'])
        post_index = next(i for i,c in enumerate(self.calls) if c[0] == 'POST')
        self.assertEqual(self.calls[post_index-1],('GET',bridge.API+'/user'))
        self.assertEqual(self.invoke('reconcile')[1]['status'],'publication_confirmed')
        self.assertEqual(self.invoke()[1]['status'],'publication_confirmed')
        self.assertEqual(sum(c[0]=='POST' for c in self.calls),1)
        self.assertEqual(runtime.status(Store(self.db),'cli-1')['result'],first['result'])

    def test_wrong_account_blocks_before_consumption(self):
        self.actor = 100
        code, result = self.invoke()
        self.assertEqual((code,result['status']),(1,'error'))
        self.assertEqual(self.calls,[('GET',bridge.API+'/user')])
        self.assertEqual(runtime.status(Store(self.db),'cli-1')['status'],'not_found')

    def test_timeout_after_post_is_reconciled_without_repost(self):
        self.http.mode = 'after_post'
        self.assertEqual(self.invoke()[1]['status'],'publication_uncertain')
        self.assertEqual(self.invoke('reconcile')[1]['status'],'publication_confirmed')
        self.assertEqual(sum(c[0]=='POST' for c in self.calls),1)

    def test_auth_pipe_rejects_regular_file_and_header_injection(self):
        fd = os.open(self.command_path,os.O_RDONLY)
        with self.assertRaises(ContractError):
            cli.read_auth_pipe(fd)
        for body in (b'Bearer x\r\nX-Other: bad', b'x'*4097):
            read_fd, write_fd = os.pipe()
            os.write(write_fd,body)
            os.close(write_fd)
            with self.assertRaises(ContractError):
                cli.read_auth_pipe(read_fd)
            with self.assertRaises(OSError):
                os.fstat(read_fd)


if __name__ == '__main__':
    unittest.main()
