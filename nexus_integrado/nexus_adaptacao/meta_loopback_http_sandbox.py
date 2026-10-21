"""Strict LOOPBACK-ONLY HTTP harness for synthetic Meta webhook fixtures.

Use exclusively with ThreadingHTTPServer(("127.0.0.1", 0), ...).
Not a live Meta endpoint and not safe to publish. Real patient POSTs always
receive 503; only locally generated, signed mock.inbound IDs can be saved.
Google, Claude, production Meta, patient booking and billing are absent.

No CLI, no production HTTP route, no patient data, no outbound transport.
"""
from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
import socket
from urllib.parse import urlsplit

from .meta_mock_durable_inbox import MockMetaDurableInbox
from .meta_webhook_handshake import verify_meta_subscription_query

_ROUTE = "/integrations/meta/webhook"
_MAX_BODY = 64 * 1024


def make_local_meta_webhook_handler(inbox: MockMetaDurableInbox, *,
                                    verify_token: str):
    """Construct an isolated handler; only 127.0.0.1 may serve or call it."""
    if not isinstance(inbox, MockMetaDurableInbox):
        raise TypeError("Inbox sintético obrigatório")
    # Validate config eagerly without disclosing the secret.
    if (type(verify_token) is not str
            or not 32 <= len(verify_token) <= 512
            or any(ord(c) < 33 or ord(c) > 126 for c in verify_token)):
        raise ValueError("Token de verificação local inválido")

    class LocalMetaHandler(BaseHTTPRequestHandler):
        server_version = "NEXUS-MetaLocal/1.0"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def _send(self, code: int, value: bytes = b"blocked",
                  kind: str = "text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(value)))
            self.send_header("Cache-Control", "no-store, private")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(value)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _local_origin_and_host(self) -> bool:
            if (self.server.server_address[0] != "127.0.0.1"
                    or self.client_address[0] != "127.0.0.1"):
                return False
            if len(self.headers.get_all("Host", [])) != 1:
                return False
            host = self.headers.get("Host")
            if host not in (f"127.0.0.1:{self.server.server_port}",
                            f"localhost:{self.server.server_port}"):
                return False
            # Client supplied reverse-proxy headers cannot attest HTTPS or
            # change a clinic/channel. No credentials/cookies in this harness.
            for name in ("Origin", "Forwarded", "X-Forwarded-For",
                         "X-Forwarded-Host", "X-Forwarded-Proto",
                         "X-Real-IP", "Cookie", "Authorization",
                         "Transfer-Encoding"):
                if self.headers.get_all(name, []):
                    return False
            return True

        def _path(self):
            # Reject absolute-form and protocol-relative targets; upstream
            # proxies can interpret their authority differently from Host.
            if not self.path.startswith("/") or self.path.startswith("//"):
                return None
            try:
                parsed = urlsplit(self.path)
            except ValueError:
                return None
            if parsed.scheme or parsed.netloc:
                return None
            return parsed

        def handle_expect_100(self):
            # Never send an interim 100 before method/path/header validation.
            self._send(417)
            return False

        def do_GET(self):
            if not self._local_origin_and_host():
                return self._send(403)
            url = self._path()
            if url is None or url.path != _ROUTE or url.fragment:
                return self._send(404)
            if self.headers.get_all("Content-Length", []):
                return self._send(400)
            if self.headers.get_all("X-Hub-Signature-256", []):
                return self._send(400)
            try:
                result = verify_meta_subscription_query(
                    raw_query=url.query, configured_verify_token=verify_token)
            except (ValueError, PermissionError):
                return self._send(403)
            # A local GET handshake test does not subscribe the Meta app.
            return self._send(200, result["body"].encode("ascii"))

        def do_POST(self):
            if not self._local_origin_and_host():
                return self._send(403)
            url = self._path()
            if url is None or url.path != _ROUTE or url.query or url.fragment:
                return self._send(404)
            if (len(self.headers.get_all("Content-Type", [])) != 1 or
                    self.headers.get("Content-Type") != "application/json"):
                return self._send(415)
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not lengths[0].isascii()
                    or not lengths[0].isdigit() or len(lengths[0]) > 8):
                # Bound digits BEFORE int conversion (Python 4300-digit guard)
                # and reject padded/huge lengths without throwing from handler.
                return self._send(411)
            size = int(lengths[0])
            if not 0 < size <= _MAX_BODY:
                return self._send(413)
            signatures = self.headers.get_all("X-Hub-Signature-256", [])
            if len(signatures) != 1:
                return self._send(403)
            # An incomplete request must not tie up a thread indefinitely.
            # This is a local test harness, not a production network server.
            try:
                self.connection.settimeout(3)
                body = self.rfile.read(size)
            except (socket.timeout, TimeoutError, OSError):
                return self._send(408)
            if len(body) != size:
                return self._send(400)
            try:
                # A syntactically real-like event is explicitly rejected by
                # the mock inbox, NEVER counted as durable real receipt.
                inbox.record_signed_mock_batch(
                    raw=body, signature=signatures[0],
                    now=datetime.now(timezone.utc))
            except PermissionError:
                return self._send(403)
            except (ValueError, TypeError):
                return self._send(503, b"real_inbox_not_ready")
            except Exception:
                # Disk full, SQLite lock, transaction/storage fault:
                # no ACK even for synthetic data.
                return self._send(503, b"storage_unavailable")
            # Only strict synthetic fixtures can reach here.
            return self._send(202, b"synthetic_persisted")

        def do_PUT(self): return self._send(405)
        def do_PATCH(self): return self._send(405)
        def do_DELETE(self): return self._send(405)
        def do_HEAD(self): return self._send(405)
        def do_OPTIONS(self): return self._send(405)

        def log_message(self, _format, *_args):
            # Never log URLs with hub.verify_token, signatures or bodies.
            return

    return LocalMetaHandler
