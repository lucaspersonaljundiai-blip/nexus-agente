"""Unmounted default-off WSGI capture boundary, NOT message processing.

No GET verification, route registry, environment/secret discovery, sends or
patient/confirmation authority. Host deployment, exact endpoint routing, bounded
HTTP input timeouts/framing, trusted TLS and core provisioning remain separate.
The 256000-byte limit matches inspect_signed_webhook and the existing Meta host.
Never parse/normalize JSON or signature before the actual core authenticates raw
bytes. Acknowledgement means committed transport evidence only, not conversation
execution. Unknown outcomes return unavailable; this adapter never retries.
"""
from .meta_authenticated_ingress_pg import PostgresAuthenticatedMetaIngress,AuthenticatedIngressReceipt

MAX_BODY=256_000
_HEADERS=(('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),
          ('Referrer-Policy','no-referrer'),('X-Robots-Tag','noindex, nofollow'))


class AuthenticatedMetaIngressHTTP:
    def __init__(self,*,ingress,enabled=False):
        if type(ingress) is not PostgresAuthenticatedMetaIngress or type(enabled) is not bool:
            raise ValueError('Explicit authenticated ingress core required')
        self._ingress,self._enabled=ingress,enabled
    def __repr__(self):return 'AuthenticatedMetaIngressHTTP(<private capture dependency>)'

    def _capture(self,environ):
        if not self._enabled:return '503 Service Unavailable',b'unavailable',()
        if environ.get('REQUEST_METHOD')!='POST':
            return '405 Method Not Allowed',b'method_not_allowed',(('Allow','POST'),)
        if (environ.get('QUERY_STRING','') or environ.get('HTTP_TRANSFER_ENCODING')
                or environ.get('HTTP_CONTENT_ENCODING') or environ.get('CONTENT_ENCODING')):
            return '400 Bad Request',b'bad_request',()
        if environ.get('CONTENT_TYPE') not in ('application/json','application/json; charset=utf-8'):
            return '415 Unsupported Media Type',b'unsupported_media_type',()
        length=environ.get('CONTENT_LENGTH')
        if type(length) is not str or not length.isascii() or not length.isdecimal():
            return '411 Length Required',b'length_required',()
        if len(length)>6:return '413 Content Too Large',b'payload_too_large',()
        size=int(length)
        if size>MAX_BODY:return '413 Content Too Large',b'payload_too_large',()
        if size<1:return '400 Bad Request',b'bad_request',()
        stream=environ.get('wsgi.input')
        if not callable(getattr(stream,'read',None)):return '400 Bad Request',b'bad_request',()
        # Read only Content-Length; probing beyond it can block a conforming WSGI
        # input. Trusted HTTP server must reject ambiguous/smuggled framing.
        raw=stream.read(size)
        if type(raw) is not bytes or len(raw)!=size:return '400 Bad Request',b'bad_request',()
        receipt=self._ingress.capture(raw,environ.get('HTTP_X_HUB_SIGNATURE_256',''))
        if type(receipt) is not AuthenticatedIngressReceipt:raise ValueError()
        return '200 OK',b'received',()

    def __call__(self,environ,start_response):
        try:
            status,body,extra=self._capture(environ)
        except Exception:
            status,body,extra='503 Service Unavailable',b'unavailable',()
        # Client/output errors propagate. Never rerun a committed capture because
        # start_response failed or the client disconnected.
        start_response(status,[('Content-Type','text/plain; charset=utf-8'),
            ('Content-Length',str(len(body))),*_HEADERS,*extra])
        return [body]
