"""Injectable V7 questionnaire endpoint. No default live mount or startup.

The private host injects an already-bound PostgreSQL store and credentials.
HTTP 200 follows a committed inbox/transition only. No send, booking, migration
or conversation provisioning is ever performed by a patient webhook.
"""
import re
from .v7_pg_conversation import V7PgConversation


class V7QuestionnaireIngress:
    def __init__(self, *, store, app_secret, phone_id, sender):
        if (type(store) is not V7PgConversation or type(app_secret) is not bytes
                or len(app_secret) < 32 or type(phone_id) is not str
                or not re.fullmatch(r'[0-9]{5,40}', phone_id)
                or type(sender) is not str or not re.fullmatch(r'[0-9]{10,15}', sender)):
            raise ValueError('Trusted V7 ingress binding required')
        self.store, self.secret, self.phone, self.sender = store, app_secret, phone_id, sender

    def receive(self, raw, signature):
        return self.store.receive(raw, signature, app_secret=self.secret,
                                  phone_id=self.phone, sender=self.sender)


def response(start, status, body):
    data = body.encode('ascii')
    start(status, [('Content-Type','text/plain; charset=ascii'),
                   ('Content-Length',str(len(data))), ('Cache-Control','no-store')])
    return [data]


class V7QuestionnaireApplication:
    def __init__(self, *, ingress_factory, host, path='/webhooks/whatsapp/v7', enabled=False):
        if (not callable(ingress_factory) or type(enabled) is not bool
                or type(host) is not str or not re.fullmatch(r'[a-z0-9.-]{1,253}', host)
                or path != '/webhooks/whatsapp/v7'):
            raise ValueError('Explicit V7 host binding required')
        self.factory, self.host, self.path, self.enabled = ingress_factory, host, path, enabled

    def __call__(self, environ, start):
        if environ.get('PATH_INFO') != self.path:
            return response(start, '404 Not Found', 'NOT_FOUND')
        if (not self.enabled or environ.get('HTTP_HOST') != self.host
                or environ.get('wsgi.url_scheme') != 'https'):
            return response(start, '503 Service Unavailable', 'DISABLED')
        if environ.get('REQUEST_METHOD') != 'POST':
            return response(start, '405 Method Not Allowed', 'METHOD_DENIED')
        try:
            if (environ.get('QUERY_STRING') or environ.get('HTTP_TRANSFER_ENCODING')
                    or environ.get('CONTENT_TYPE','').lower() not in
                        ('application/json', 'application/json; charset=utf-8')):
                raise ValueError()
            size = environ.get('CONTENT_LENGTH', '')
            signature = environ.get('HTTP_X_HUB_SIGNATURE_256', '')
            if (not re.fullmatch(r'[0-9]{1,5}', size) or not 1 <= int(size) <= 32768
                    or not re.fullmatch(r'sha256=[0-9a-f]{64}', signature)):
                raise ValueError()
            raw = environ['wsgi.input'].read(int(size))
            if type(raw) is not bytes or len(raw) != int(size):
                raise ValueError()
        except Exception:
            return response(start, '403 Forbidden', 'DENIED')
        try:
            ingress = self.factory()
            if type(ingress) is not V7QuestionnaireIngress:
                raise ValueError()
            result = ingress.receive(raw, signature)
        except Exception:
            return response(start, '503 Service Unavailable', 'NOT_COMMITTED')
        if result not in ('ANSWER_COMMITTED', 'ANSWER_REPLAY'):
            return response(start, '503 Service Unavailable', 'NOT_COMMITTED')
        return response(start, '200 OK', 'EVENT_COMMITTED')
