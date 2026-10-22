"""Not-deployed ASGI Meta webhook framing preflight, OFFLINE/NO-ACK ONLY.

This ASGI call boundary makes original header multiplicity visible (unlike
WSGI), but neither ASGI scope["scheme"] nor the injected trusted-edge flag
proves the true Internet/TLS endpoint. Only independently audited server code
may set scope["nexus.trusted_tls_edge"]; NEVER derive it from client headers.
No server is started here. No credentials, transport, inbox persistence or
production webhook acknowledgement. Even valid signed POSTs receive 503.
"""
from __future__ import annotations

import re

from .meta_webhook_preflight_wsgi import MetaWebhookPreflightWSGI
from .meta_webhook_http_contract import inspect_meta_http_contract

_PATH=b"/integrations/meta/webhook"
_MAX_BODY=65536
_MAX_HEADER_BYTES=8192
_MAX_HEADERS=48
_MAX_FRAMES=128
_MAX_QUERY=4096
_TOKEN_NAME=re.compile(rb"[!#$%&'*+.^_\x60|~0-9a-z-]+\Z")
_FORBIDDEN=frozenset((
    b"forwarded",b"x-forwarded-proto",b"x-forwarded-host",
    b"x-forwarded-for",b"x-real-ip",b"transfer-encoding",
    b"content-encoding",b"origin",b"authorization",b"cookie",
    b"expect",b"upgrade",b"proxy-authorization",b"te",
))
_REASON={
    200:b"OK",400:b"blocked",403:b"blocked",404:b"blocked",
    405:b"blocked",411:b"blocked",413:b"blocked",
    415:b"blocked",503:b"inbound_not_ready",
}


class MetaWebhookPreflightASGI:
    """Strict streaming boundary; GET explicitly disabled unless test opt-in."""

    def __init__(self, *, public_host: str, verify_token: str,
                 app_secret: bytes, clinic_phone_ids: dict[str,str],
                 enable_test_get: bool=False):
        # Keep exactly the same strict configuration constraints as WSGI.
        checked=MetaWebhookPreflightWSGI(
            public_host=public_host,verify_token=verify_token,
            app_secret=app_secret,clinic_phone_ids=clinic_phone_ids,
            enable_test_get=enable_test_get)
        self._host=checked._host.encode("ascii")
        self._verify=checked._token
        self._secret=checked._app_secret
        self._routes=checked._routes
        self._get_enabled=checked._get_enabled

    def __repr__(self):
        return "MetaWebhookPreflightASGI(preproduction_only=True, no_provider_ack=True)"

    @staticmethod
    async def _response(send, status: int, body: bytes=b"blocked"):
        headers=[
            (b"content-type",b"text/plain; charset=utf-8"),
            (b"cache-control",b"no-store, private"),
            (b"x-content-type-options",b"nosniff"),
            (b"x-frame-options",b"DENY"),
            (b"referrer-policy",b"no-referrer"),
            (b"content-security-policy",
             b"default-src 'none'; frame-ancestors 'none'"),
            (b"content-length",str(len(body)).encode("ascii")),
        ]
        if status==503:
            headers.append((b"retry-after",b"60"))
        await send({"type":"http.response.start","status":status,"headers":headers})
        await send({"type":"http.response.body","body":body,"more_body":False})

    @staticmethod
    def _headers(raw) -> dict[bytes,bytes]:
        if type(raw) not in (list,tuple) or len(raw)>_MAX_HEADERS:
            raise ValueError("Unsupported raw header envelope")
        total=0
        normalized={}
        for item in raw:
            if type(item) not in (tuple,list) or len(item)!=2:
                raise ValueError("Invalid header pair")
            key,value=item
            if (type(key) is not bytes or type(value) is not bytes or
                    not _TOKEN_NAME.fullmatch(key) or
                    not value.isascii() or
                    any(b<32 or b==127 for b in value)):
                raise ValueError("Noncanonical or unsafe raw header")
            total+=len(key)+len(value)
            if total>_MAX_HEADER_BYTES:
                raise ValueError("Raw headers exceed policy")
            if key in normalized:
                raise ValueError("Duplicate raw HTTP header")
            if key in _FORBIDDEN:
                raise PermissionError("Unsafe request header")
            normalized[key]=value
        return normalized

    @staticmethod
    async def _read_body(receive, expected_length: int) -> tuple[int,bytes]:
        """Bound frames and bytes; reject early disconnect and chunk overflow.

        External ASGI server must enforce its own read timeout and ingress
        limits. This local component does not establish those safeguards.
        """
        data=bytearray()
        for _ in range(_MAX_FRAMES):
            try:
                event=await receive()
            except (OSError,ValueError,TypeError):
                return 400,b""
            if type(event) is not dict or event.get("type")!="http.request":
                return 400,b""
            chunk=event.get("body",b"")
            more=event.get("more_body",False)
            if type(chunk) is not bytes or type(more) is not bool:
                return 400,b""
            if len(data)+len(chunk)>_MAX_BODY:
                return 413,b""
            if len(data)+len(chunk)>expected_length:
                return 400,b""
            data.extend(chunk)
            if not more:
                if len(data)!=expected_length:
                    return 400,b""
                return 200,bytes(data)
        return 400,b""

    async def __call__(self, scope, receive, send):
        if type(scope) is not dict or scope.get("type")!="http":
            raise TypeError("HTTP ASGI scope required")
        respond=lambda status,body=b"blocked":self._response(send,status,body)
        # The flag must be set only by trusted server middleware. A request
        # header with this same name cannot set or validate it.
        if (scope.get("scheme")!="https" or
                scope.get("nexus.trusted_tls_edge") is not True):
            return await respond(403)
        if (scope.get("path")!=_PATH.decode("ascii") or
                scope.get("raw_path")!=_PATH or
                scope.get("root_path") not in (None,"")):
            return await respond(404)
        try:
            headers=self._headers(scope.get("headers"))
        except PermissionError:
            return await respond(403)
        except (ValueError,TypeError):
            return await respond(400)
        if headers.get(b"host")!=self._host:
            return await respond(404)
        query=scope.get("query_string",b"")
        if type(query) is not bytes or len(query)>_MAX_QUERY:
            return await respond(400)
        method=scope.get("method")
        if method=="GET":
            if not self._get_enabled:
                return await respond(503,b"subscription_disabled")
            if (headers.get(b"content-length") is not None or
                    headers.get(b"content-type") is not None or
                    headers.get(b"x-hub-signature-256") is not None):
                return await respond(400)
            status,body=await self._read_body(receive,0)
            if status!=200:
                return await respond(status)
            try:
                query_string=query.decode("ascii")
                result=inspect_meta_http_contract(
                    method="GET",path=_PATH.decode("ascii"),
                    is_https_attested=True,raw_query=query_string,
                    configured_verify_token=self._verify,
                    app_secret=self._secret,clinic_phone_ids=self._routes)
            except (ValueError,PermissionError,TypeError,UnicodeDecodeError):
                return await respond(403)
            return await respond(200,result["body"].encode("ascii"))
        if method!="POST":
            return await respond(405)
        if query:
            return await respond(400)
        if headers.get(b"content-type")!=b"application/json":
            return await respond(415)
        length=headers.get(b"content-length")
        if (type(length) is not bytes or len(length)>6 or
                not length.isascii() or not length.isdigit() or
                length.startswith(b"0")):
            return await respond(411)
        expected=int(length)
        if expected>_MAX_BODY:
            return await respond(413)
        signature=headers.get(b"x-hub-signature-256")
        if (type(signature) is not bytes or len(signature)!=71 or
                not signature.startswith(b"sha256=")):
            return await respond(403)
        status,body=await self._read_body(receive,expected)
        if status!=200:
            return await respond(status)
        try:
            result=inspect_meta_http_contract(
                method="POST",path=_PATH.decode("ascii"),
                is_https_attested=True,raw_body=body,
                signature=signature.decode("ascii"),
                configured_verify_token=self._verify,
                app_secret=self._secret,clinic_phone_ids=self._routes)
        except PermissionError:
            return await respond(403)
        except (ValueError,TypeError,KeyError,UnicodeDecodeError):
            return await respond(400)
        if (result.get("http_status")!=503 or
                result.get("verified_post_queued") is not False or
                result.get("provider_ack_allowed") is not False):
            return await respond(503)
        # No production-grade durable consumer; ACK of 200 is forbidden.
        return await respond(503,b"inbound_not_ready")
