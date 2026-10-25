"""Finite-read, single-worker HTTP mount. No file serving or automatic preflight."""
import io
import os
import re
import socket
import threading
import time
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler

from analyst.operational.identity_admin import IdentityAdmin, Trust, MAX_BODY
from analyst.operational.github_cli import Parser, public_json, read_auth_pipe

READ_SECONDS = 2.0


class SilentErrors:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


class BoundedHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass

    def get_stderr(self):
        return SilentErrors()

    def send_error(self, code, message=None, explain=None):
        # Never echo request line/path/headers or exception text.
        body = b'{"status":"request_rejected"}'
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Connection','close')
        self.end_headers()
        self.wfile.write(body)

    def parse_request(self):
        if not super().parse_request():
            return False
        if time.monotonic() >= self.read_deadline:
            return False
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or self.headers.get('Expect') or len(lengths) > 1:
            self.send_error(400)
            return False
        size = lengths[0] if lengths else '0'
        if not re.fullmatch(r'[0-9]{1,4}',size):
            self.send_error(400)
            return False
        if int(size) > MAX_BODY:
            self.send_error(413)
            return False
        # Buffer BEFORE WSGI/auth, under the absolute connection-read deadline.
        # Partial/trickled bodies cannot extend that deadline.
        body = self.rfile.read(int(size))
        if len(body) != int(size):
            self.send_error(400)
            return False
        if time.monotonic() >= self.read_deadline:
            return False
        self.read_timer.cancel()
        self.rfile.close()
        self.rfile = io.BytesIO(body)
        return True

    def handle(self):
        def interrupt_read():
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.read_deadline = time.monotonic() + self.server.read_seconds
        self.read_timer = threading.Timer(self.server.read_seconds, interrupt_read)
        self.read_timer.daemon = True
        self.read_timer.start()
        try:
            super().handle()
        except Exception:
            pass  # Disconnect/timeout: no request or exception logging.
        finally:
            self.read_timer.cancel()


class BoundedServer(WSGIServer):
    # Synchronous server: exactly one accepted request handled at a time. Kernel
    # backlog is small, not a global rate limit or availability guarantee.
    request_queue_size = 1
    read_seconds = READ_SECONDS

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(self.read_seconds)
        return conn, address

    def handle_error(self, request, client_address):
        pass


def make_server(port, *, app=None, host='0.0.0.0'):
    server = BoundedServer((host, port), BoundedHandler)
    server.set_app(IdentityAdmin() if app is None else app)
    return server


def host_application(*, enabled=False, policy_path=None, auth_fd=None, repository_read=False):
    """Only explicit host file + inherited pipe; never consult visitor fields."""
    app_type = IdentityAdmin
    if repository_read is True:
        from analyst.operational.repository_read import RepositoryReadAdmin
        app_type = RepositoryReadAdmin
    closed = app_type()
    if enabled is not True or policy_path is None or auth_fd is None:
        return closed
    try:
        policy = public_json(policy_path)
        if type(policy) is not dict or policy.keys() != {
                'audience','account_login','account_id','public_key_hex','capability_kind'}:
            return closed
        key = policy['public_key_hex']
        if type(key) is not str or not re.fullmatch('[0-9a-f]{64}',key):
            return closed
        # Validate all public configuration before touching the private pipe.
        header = None
        app = app_type(enabled=True, trust=Trust(policy['audience'],
            policy['account_login'],policy['account_id'],bytes.fromhex(key)),
            capability_kind=policy['capability_kind'], authorization_header=lambda:header)
        if not app.active:
            return closed
        header = read_auth_pipe(auth_fd)
        return app
    except Exception:
        return closed


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument('--enable',action='store_true')
    parser.add_argument('--host-policy')
    parser.add_argument('--auth-fd',type=int)
    parser.add_argument('--repository-read',action='store_true')
    try:
        args = parser.parse_args(argv)
    except Exception:
        raise SystemExit('invalid host arguments') from None
    # PORT is nonsecret host configuration, not an assumed credential variable.
    port = os.environ.get('PORT','8000')
    if not re.fullmatch(r'[0-9]{1,5}',port) or not 1 <= int(port) <= 65535:
        raise SystemExit('invalid PORT')
    app = host_application(enabled=args.enable,policy_path=args.host_policy,auth_fd=args.auth_fd,
                           repository_read=args.repository_read)
    with make_server(int(port),app=app) as server:
        server.serve_forever(poll_interval=0.2)


if __name__ == '__main__':
    main()

