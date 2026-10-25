"""Loopback-only server tests; no external network or credential reads."""
import http.client
import socket
import threading
import time
import unittest
from unittest.mock import Mock, patch

from analyst.operational import identity_server as server


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock(wraps=server.IdentityAdmin())
        self.http = server.make_server(0,host='127.0.0.1',app=self.app)
        self.http.read_seconds = 0.15
        self.thread = threading.Thread(target=self.http.serve_forever,kwargs={'poll_interval':0.01})
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(2)

    def request(self, method, path, body=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=2)
        try:
            conn.request(method,path,body=body)
            response=conn.getresponse()
            return response.status,response.read(),response.getheader('Cache-Control')
        finally:
            conn.close()

    def raw(self, payload, half_close=False):
        with socket.create_connection(('127.0.0.1',self.http.server_port),timeout=2) as conn:
            conn.sendall(payload)
            if half_close:
                conn.shutdown(socket.SHUT_WR)
            result=b''
            while True:
                part=conn.recv(4096)
                if not part:
                    return result
                result+=part

    def test_health_closed_admin_and_no_file_serving(self):
        with patch.object(server,'read_auth_pipe') as secret:
            self.assertEqual(self.request('GET','/health'),(200,b'{"status":"ok"}','no-store'))
            self.assertEqual(self.request('POST','/admin/github-identity-read',b'{}')[0],503)
            self.assertEqual(self.request('GET','/README.md')[0],404)
            self.assertFalse(server.host_application(enabled=True).active)
            secret.assert_not_called()

    def test_oversize_duplicate_length_and_transfer_encoding_before_app(self):
        for headers in (b'Content-Length: 4097',b'Content-Length: 2\r\nContent-Length: 2',
                        b'Transfer-Encoding: chunked'):
            result=self.raw(b'POST /admin/github-identity-read HTTP/1.1\r\nHost: localhost\r\n'+headers+b'\r\n\r\n')
            self.assertTrue(b' 400 ' in result or b' 413 ' in result)
        self.app.assert_not_called()

    def test_interrupted_and_timed_out_body_never_reach_app_and_server_recovers(self):
        prefix=b'POST /admin/github-identity-read HTTP/1.1\r\nHost: localhost\r\nContent-Length: 8\r\n\r\nx'
        self.assertIn(b' 400 ',self.raw(prefix,half_close=True))
        start=time.monotonic()
        self.raw(prefix)
        self.assertLess(time.monotonic()-start,1.5)
        self.app.assert_not_called()
        self.assertEqual(self.request('GET','/health')[0],200)

    def test_incomplete_headers_deadline_and_single_server_worker(self):
        first=socket.create_connection(('127.0.0.1',self.http.server_port),timeout=2)
        try:
            first.sendall(b'GET /health HTTP/1.1\r\nHost:')
            time.sleep(0.03)
            self.app.assert_not_called()
            self.assertEqual(self.request('GET','/health')[0],200)
            self.assertEqual(first.recv(4096),b'')
            self.assertEqual(self.app.call_count,1)
        finally:
            first.close()


if __name__ == '__main__':
    unittest.main()
