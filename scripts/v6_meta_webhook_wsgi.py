"""Disabled-by-default WSGI Meta bridge for a single authorized V6 TEST offer.

This module reads no credentials or DB connection strings. It never calls
Google Calendar, sends WhatsApp messages, or creates a booking directly.
The private host must supply an enrolled V6PrivatePilotComposition that
commits the two signed click events before this endpoint acknowledges them.
The existing Render standby remains the deployed entrypoint until all
private database, Meta and Google gates have independent approval.
"""
from http import HTTPStatus
from hmac import compare_digest
from urllib.parse import parse_qs

from .v6_private_pilot_composition import V6PrivatePilotComposition

_MAX_BODY = 65536
_MAX_QUERY = 4096
_ACCEPTED = frozenset({
    "SELECTED", "SELECTION_REPLAY", "CONFIRMED_CLICK", "CONFIRMATION_REPLAY"
})


def make_v6_meta_wsgi(pilot, *, offer_ref, verify_token, enabled=False):
    """Factory for a trusted server, never called from untrusted HTTP input."""
    if (type(enabled) is not bool or type(offer_ref) is not str
            or not 1 <= len(offer_ref) <= 128
            or type(verify_token) is not str or not 32 <= len(verify_token) <= 256
            or not all(33 <= ord(ch) <= 126 for ch in verify_token)
            or (enabled and (
                type(pilot) is not V6PrivatePilotComposition
                or pilot._enabled is not True))):
        raise PermissionError("Private Meta V6 webhook configuration required")

    def answer(start, code, body, *, method="GET"):
        status = HTTPStatus(code)
        content = body.encode("utf-8")
        start(f"{status.value} {status.phrase}", [
            ("Content-Type", "text/plain; charset=utf-8"),
            ("Content-Length", str(len(content))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
        ])
        return [b"" if method == "HEAD" else content]

    def application(environ, start_response):
        method = environ.get("REQUEST_METHOD", "")
        path = environ.get("PATH_INFO", "")
        if path == "/healthz" and method in ("GET", "HEAD"):
            return answer(start_response, 200, "V6_RECEIVER_PRESENT_NOT_READY",
                          method=method)
        if path == "/readyz" and method in ("GET", "HEAD"):
            return answer(start_response, 503, "V6_PRIVATE_GATES_PENDING",
                          method=method)
        if path != "/webhooks/whatsapp" or method not in ("GET", "POST"):
            return answer(start_response, 404, "NOT_FOUND", method=method)
        if not enabled:
            return answer(start_response, 503, "V6_TEST_NOT_AUTHORIZED",
                          method=method)
        if method == "GET":
            raw = environ.get("QUERY_STRING", "")
            if type(raw) is not str or len(raw) > _MAX_QUERY:
                return answer(start_response, 403, "DENIED")
            params = parse_qs(raw, keep_blank_values=True,
                              strict_parsing=False)
            mode = params.get("hub.mode", [])
            token = params.get("hub.verify_token", [])
            challenge = params.get("hub.challenge", [])
            if (mode != ["subscribe"] or len(token) != 1
                    or len(challenge) != 1
                    or not challenge[0].isascii()
                    or not challenge[0].isdecimal()
                    or not 1 <= len(challenge[0]) <= 64
                    or not token[0].isascii()
                    or not compare_digest(verify_token, token[0])):
                return answer(start_response, 403, "DENIED")
            return answer(start_response, 200, challenge[0])

        # Meta POST: never treat an unauthenticated body as authorization.
        sig = environ.get("HTTP_X_HUB_SIGNATURE_256", "")
        size = environ.get("CONTENT_LENGTH")
        if (type(sig) is not str or not sig.startswith("sha256=")
                or len(sig) != 71 or type(size) is not str
                or len(size) > 5 or not size.isdecimal()):
            return answer(start_response, 403, "DENIED")
        n = int(size)
        if n < 1 or n > _MAX_BODY:
            return answer(start_response, 413, "TOO_LARGE")
        try:
            inp = environ.get("wsgi.input")
            # WSGI input is bounded by CONTENT_LENGTH; framing validation
            # belongs to the server, so never request an extra byte.
            raw = inp.read(n)
            if type(raw) is not bytes or len(raw) != n:
                return answer(start_response, 400, "INVALID_BODY")
            # The private offer store checks the database time; the caller
            # supplies its own aware clock only for Meta token verification.
            from datetime import datetime, timezone
            outcome = pilot.receive_click(raw, sig, offer_ref=offer_ref,
                                          now=datetime.now(timezone.utc))
            if outcome in _ACCEPTED:
                # The underlying transaction has COMMITTED before Meta ACK.
                return answer(start_response, 200, "ACCEPTED")
            return answer(start_response, 403, "DENIED")
        except Exception:
            # A DB outage must not be acknowledged as a successful click.
            return answer(start_response, 503, "V6_INGRESS_UNAVAILABLE")
    return application

