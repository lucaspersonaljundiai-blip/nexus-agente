"""Not-deployed WSGI boundary for a future Meta HTTPS webhook.

This module NEVER starts a listener, persists events, sends WhatsApp messages,
or acknowledges a live POST. Even a correctly signed payload gets HTTP 503.
The GET subscription handshake is DISABLED by default and must be opted in
explicitly for a separately audited, private reverse-proxy integration.

A WSGI environ cannot prove true TLS termination, header multiplicity or
network identity. "nexus.trusted_tls_edge" MUST be set only by independently
audited in-process infrastructure, never populated from a request header.
NO production deployment is authorized by this demonstration adapter.
"""
from __future__ import annotations

from io import BytesIO
import re

from .meta_webhook_http_contract import inspect_meta_http_contract

_MAX_BODY=64*1024
_ROUTE="/integrations/meta/webhook"
_HOST=re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
                 r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_MAX_QUERY=4096
_REJECT_HEADERS=(
    "HTTP_FORWARDED","HTTP_X_FORWARDED_PROTO","HTTP_X_FORWARDED_HOST",
    "HTTP_X_FORWARDED_FOR","HTTP_X_REAL_IP","HTTP_TRANSFER_ENCODING",
    "HTTP_CONTENT_ENCODING","HTTP_ORIGIN","HTTP_AUTHORIZATION",
    "HTTP_COOKIE","HTTP_EXPECT",
)
_SECURITY_HEADERS=(
    ("Content-Type","text/plain; charset=utf-8"),
    ("Cache-Control","no-store, private"),
    ("X-Content-Type-Options","nosniff"),
    ("X-Frame-Options","DENY"),
    ("Referrer-Policy","no-referrer"),
    ("Content-Security-Policy","default-src 'none'; frame-ancestors 'none'"),
)


class MetaWebhookPreflightWSGI:
    """HTTP framing rehearsal, not a publicly deployable webhook service."""

    def __init__(self, *, public_host: str, verify_token: str,
                 app_secret: bytes, clinic_phone_ids: dict[str,str],
                 enable_test_get: bool=False):
        if (type(public_host) is not str or
                not _HOST.fullmatch(public_host) or
                public_host in ("localhost","example.com") or
                public_host.endswith(".local") or
                public_host.endswith(".invalid") or
                len(public_host)>253):
            raise ValueError("Explicit HTTPS callback host required")
        if (type(verify_token) is not str or
                not 32<=len(verify_token)<=512 or
                any(not 33<=ord(c)<=126 for c in verify_token)):
            raise ValueError("Private Meta verify token required")
        if type(app_secret) is not bytes or len(app_secret)<32:
            raise ValueError("Strong private Meta app secret required")
        if (type(clinic_phone_ids) is not dict or not clinic_phone_ids or
                len(set(clinic_phone_ids.values()))!=len(clinic_phone_ids) or
                any(type(k) is not str or not k or
                    type(v) is not str or not v.isascii() or
                    not v.isdecimal() or not 5<=len(v)<=40
                    for k,v in clinic_phone_ids.items())):
            raise ValueError("Unambiguous clinic phone routing required")
        if type(enable_test_get) is not bool:
            raise ValueError("Explicit GET opt-in must be a boolean")
        self._host=public_host
        self._token=verify_token
        self._app_secret=app_secret
        self._routes=dict(clinic_phone_ids)
        self._get_enabled=enable_test_get

    def __repr__(self) -> str:
        return "MetaWebhookPreflightWSGI(preproduction_only=True, no_provider_ack=True)"

    @staticmethod
    def _reply(start_response, code: int, text: bytes):
        description={
            200:"OK",400:"Bad Request",403:"Forbidden",404:"Not Found",
            405:"Method Not Allowed",411:"Length Required",413:"Content Too Large",
            415:"Unsupported Media Type",503:"Service Unavailable",
        }.get(code,"Service Unavailable")
        headers=[*_SECURITY_HEADERS,("Content-Length",str(len(text)))]
        if code==503:
            headers.append(("Retry-After","60"))
        start_response(str(code)+" "+description,headers)
        return [text]

    def __call__(self, environ, start_response):
        """No trust from X-Forwarded-Proto: edge attestation is app-owned."""
        blocked=lambda code: self._reply(start_response,code,b"blocked")
        if not isinstance(environ,dict) or not callable(start_response):
            raise TypeError("WSGI environ/start_response required")
        if (environ.get("nexus.trusted_tls_edge") is not True or
                environ.get("wsgi.url_scheme")!="https"):
            return blocked(403)
        if any(environ.get(header) is not None for header in _REJECT_HEADERS):
            return blocked(403)
        if (environ.get("HTTP_HOST")!=self._host or
                environ.get("PATH_INFO")!=_ROUTE or
                environ.get("SCRIPT_NAME") not in ("",None) or
                environ.get("HTTP_CONNECTION","").lower() not in ("","close")):
            return blocked(404)
        method=environ.get("REQUEST_METHOD")
        query=environ.get("QUERY_STRING","")
        if type(query) is not str or len(query)>_MAX_QUERY:
            return blocked(400)
        if method=="GET":
            if not self._get_enabled:
                return self._reply(start_response,503,b"subscription_disabled")
            if (environ.get("CONTENT_LENGTH") not in (None,"") or
                    environ.get("CONTENT_TYPE") not in (None,"") or
                    environ.get("HTTP_X_HUB_SIGNATURE_256") is not None or
                    environ.get("wsgi.input") not in (None,)):
                return blocked(400)
            try:
                response=inspect_meta_http_contract(
                    method="GET",path=_ROUTE,is_https_attested=True,
                    raw_query=query,configured_verify_token=self._token,
                    app_secret=self._app_secret,clinic_phone_ids=self._routes)
            except (ValueError,PermissionError,TypeError):
                return blocked(403)
            body=response["body"].encode("ascii")
            return self._reply(start_response,200,body)
        if method!="POST":
            return blocked(405)
        if query:
            return blocked(400)
        if environ.get("CONTENT_TYPE")!="application/json":
            return blocked(415)
        length=environ.get("CONTENT_LENGTH")
        if (type(length) is not str or not length.isascii()
                or not length.isdigit() or len(length)>6
                or length.startswith("0")):
            return blocked(411)
        count=int(length)
        if not 0<count<=_MAX_BODY:
            return blocked(413)
        signature=environ.get("HTTP_X_HUB_SIGNATURE_256")
        if (type(signature) is not str or len(signature)!=71 or
                not signature.startswith("sha256=")):
            return blocked(403)
        source=environ.get("wsgi.input")
        if source is None or not callable(getattr(source,"read",None)):
            return blocked(400)
        try:
            raw=source.read(count)
        except (OSError,ValueError,TypeError):
            return blocked(400)
        if type(raw) is not bytes or len(raw)!=count:
            return blocked(400)
        try:
            inspect_meta_http_contract(
                method="POST",path=_ROUTE,is_https_attested=True,
                raw_body=raw,signature=signature,
                configured_verify_token=self._token,
                app_secret=self._app_secret,clinic_phone_ids=self._routes)
        except PermissionError:
            return blocked(403)
        except (ValueError,TypeError,KeyError):
            return blocked(400)
        # Deliberately refuse delivery even if valid; no trusted durable
        # production consumer yet, and a 200 would suppress provider retries.
        return self._reply(start_response,503,b"inbound_not_ready")
