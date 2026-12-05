"""Append-only signed inbox for the explicitly enabled solo durable V8 session.

No Meta send token or owner database connection is loaded by the public host.
The private worker independently authenticates every queued packet again.
"""
import base64
import hmac
import json
import re
from datetime import datetime, timezone

from .v7_questionnaire_wsgi import response, V7QuestionnaireApplication
from .v8_session_protocol import inspect_incoming


RECEIVER = 'srv-dbt3p661egvs73fb8q7g'
HOST = 'nexus-v6-standby-teste.onrender.com'
PATIENT = '5511995814886'
PHONE = '1368227223044885'


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate private binding field')
    return result


def session_binding(env):
    binding = json.loads(env['NEXUS_V8_SESSION_BINDING_JSON'], object_pairs_hook=_unique)
    return _validated_binding(binding)


def _validated_binding(binding):
    fields = {'session_id', 'clinic_id', 'calendar_id', 'sender', 'phone_id'}
    if (type(binding) is not dict or set(binding) != fields
            or any(type(v) is not str or not 1 <= len(v) <= 250 for v in binding.values())
            or not re.fullmatch(r'v8s-[a-z0-9-]{8,80}', binding['session_id'])
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}', binding['clinic_id'])
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@-]{2,249}', binding['calendar_id'])
            or binding['sender'] != PATIENT or binding['phone_id'] != PHONE
            or binding['calendar_id'].casefold() in ('primary', 'default', 'personal', 'principal')):
        raise PermissionError('Exact solo V8 session binding required')
    return dict(binding)


class V8SessionIngress:
    def __init__(self, *, store, binding, app_secret, digest_key,
                 clock=lambda: datetime.now(timezone.utc), intake_store=None, native_receipts=None):
        if (not callable(getattr(store, 'snapshot', None))
                or not callable(getattr(store, 'enqueue_raw', None))
                or not callable(clock) or type(app_secret) is not bytes
                or not 32 <= len(app_secret) <= 8192
                or type(digest_key) is not bytes or len(digest_key) != 32):
            raise PermissionError('Private session ingress dependencies required')
        if intake_store is not None and any(not callable(getattr(intake_store, name, None))
                for name in ('snapshot', 'enqueue_raw', 'receipt_route')):
            raise PermissionError('Private fresh intake ingress dependencies required')
        self.store, self.binding, self.secret, self.key, self.clock = (
            store, _validated_binding(binding), app_secret, digest_key, clock)
        self.intake_store = intake_store
        self.native_receipts = native_receipts

    def receive(self, raw, signature):
        b = self.binding
        # Authenticate the exact original bytes before even reading private
        # session state. The worker repeats this verification after dequeue.
        event = inspect_incoming(raw, signature, app_secret=self.secret, digest_key=self.key,
            clinic_id=b['clinic_id'], phone_id=b['phone_id'], sender=b['sender'], now=self.clock())
        store, identity, field = self.store, b['session_id'], 'session_id'
        if (self.intake_store is not None or self.native_receipts is not None) and event['kind'] == 'STATUS':
            # A delayed receipt belongs to the exact accepted outbound message,
            # even after a new intake becomes the active user route. A callback
            # racing the provider's POST response is not ACKed until its owner
            # can be found durably; it cannot confirm any intake or booking.
            original = (self.intake_store.receipt_route(event['provider_event_id'],
                clinic_id=b['clinic_id'], sender_digest=event['sender_digest'], phone_id=b['phone_id'])
                if self.intake_store is not None else None)
            native = self.native_receipts.receipt_route(event) if self.native_receipts is not None else None
            if original is not None and native is not None:
                return 'DENIED'
            route = original if original is not None else native
            if route is None:
                return 'NOT_COMMITTED'
            if route['kind'] not in ('INTAKE', 'SESSION'):
                return 'DENIED'
            identity = route['id']
            if route['kind'] == 'INTAKE':
                store, field = self.intake_store, 'intake_id'
        snapshot = store.snapshot(identity)
        if snapshot is None and self.intake_store is not None and event['kind'] != 'STATUS':
            store, field = self.intake_store, 'intake_id'
            snapshot = store.snapshot(identity)
        if (snapshot is None or snapshot.get('self_review_approved') is not True
                or (snapshot.get(field), snapshot.get('clinic_id'), snapshot.get('calendar_id'),
                    snapshot.get('patient_sender'), snapshot.get('professional_sender'), snapshot.get('phone_id'))
                != (identity, b['clinic_id'], b['calendar_id'], b['sender'], b['sender'], b['phone_id'])):
            return 'DENIED'
        if not hmac.compare_digest(snapshot['sender_digest'], event['sender_digest']):
            return 'DENIED'
        return store.enqueue_raw(identity, raw=raw, signature=signature,
                                 event_digest=event['event_digest'])['status']


def build_multi_ingress(env):
    from .v8_session_store import V8SessionStore
    from .v8_intake_store import V8IntakeStore
    from .v8_multi_ingress import V8MultiIngress
    from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    secret = env['NEXUS_V6_META_APP_SECRET'].encode('ascii')
    if len(key) != 32 or len(secret) < 32:
        raise PermissionError('Private session authentication required')
    solo = session_binding(env)    # clinic and calendar of this deployment; no Google enrollment needed here
    base = dict(clinic_id=solo['clinic_id'], calendar_id=solo['calendar_id'],
                professional_sender=env['NEXUS_V8_PROFESSIONAL_SENDER'], phone_id=env['NEXUS_V8_PHONE_ID'])
    if env.get('NEXUS_V8_PROFESSIONAL_ID') and env.get('NEXUS_V8_UNIT_ID'):
        base.update(professional_id=env['NEXUS_V8_PROFESSIONAL_ID'], unit_id=env['NEXUS_V8_UNIT_ID'])
    auth = lambda: env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES'
    conn = lambda: connect_v6_write(env['NEXUS_V6_INGRESS_DATABASE_URL'])
    return V8MultiIngress(store=V8SessionStore(conn, current_authority=auth, enabled=True),
        intake_store=V8IntakeStore(conn, current_authority=lambda: auth()
            and env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') == 'YES', enabled=True),
        base_binding=base, app_secret=secret, digest_key=key)


def _log(code):
    """Fixed diagnostic codes only: never request content, numbers or secrets."""
    try:
        print(code, flush=True)
    except Exception:
        pass


def _limited(start):
    data = b'NOT_COMMITTED'
    start('503 Service Unavailable', [('Content-Type','text/plain; charset=ascii'),
        ('Content-Length',str(len(data))), ('Cache-Control','no-store'), ('Retry-After','60')])
    return [data]


class V8SessionApplication:
    def __init__(self, *, factory, enabled=False, verify_token=None, guard=None):
        self.factory, self.enabled = factory, enabled is True
        # Default-off abuse guard (spec #350). None keeps the legacy path exactly.
        self.guard = guard
        # The original GET verification parser remains the only challenge path.
        self.verify = V7QuestionnaireApplication(ingress_factory=lambda: None,
            host=HOST, enabled=self.enabled, verify_token=verify_token)

    def __call__(self, environ, start):
        if environ.get('PATH_INFO') != '/webhooks/whatsapp/v8':
            return response(start, '404 Not Found', 'NOT_FOUND')
        if (not self.enabled or environ.get('HTTP_HOST') != HOST
                or environ.get('wsgi.url_scheme') != 'https'):
            _log('V8_INGRESS_DISABLED_OR_HOST')
            return response(start, '503 Service Unavailable', 'DISABLED')
        if environ.get('REQUEST_METHOD') == 'GET':
            request = dict(environ, PATH_INFO='/webhooks/whatsapp/v7')
            return self.verify(request, start)
        if environ.get('REQUEST_METHOD') != 'POST':
            return response(start, '405 Method Not Allowed', 'METHOD_DENIED')
        try:
            if (environ.get('QUERY_STRING') or environ.get('HTTP_TRANSFER_ENCODING')
                    or environ.get('CONTENT_TYPE', '').lower() not in
                    ('application/json', 'application/json; charset=utf-8')):
                raise ValueError()
            length, signature = environ.get('CONTENT_LENGTH', ''), environ.get('HTTP_X_HUB_SIGNATURE_256', '')
            if re.fullmatch(r'[0-9]{1,18}',length) and int(length)>32768:
                self._deny('V8_INGRESS_PAYLOAD_TOO_LARGE')
                return response(start,'413 Payload Too Large','PAYLOAD_TOO_LARGE')
            if (not re.fullmatch(r'[0-9]{1,5}', length) or not 1 <= int(length) <= 32768
                    or not re.fullmatch(r'sha256=[0-9a-f]{64}', signature)):
                raise ValueError()
            raw = environ['wsgi.input'].read(int(length))
            if type(raw) is not bytes or len(raw) != int(length):
                raise ValueError()
        except Exception:
            self._deny('V8_INGRESS_DENIED_FORMAT')
            return response(start, '403 Forbidden', 'DENIED')
        guard = self.guard
        if guard is not None:
            # G1: authenticate the original bytes before any store or database.
            if not guard.signature_valid(raw, signature):
                self._deny('V8_INGRESS_DENIED_AUTH')
                return response(start, '403 Forbidden', 'DENIED')
            # G3: identical signed bytes already durably committed by this process.
            if guard.already_committed(raw):
                _log('V8_INGRESS_REPLAY_CACHED')
                return response(start, '200 OK', 'EVENT_COMMITTED')
            # G4: nothing is written; the provider retries after Retry-After.
            limited = guard.admit(raw)
            if limited is not None:
                _log('V8_INGRESS_RATE_LIMITED_' + limited)
                return _limited(start)
        try:
            ingress = self.factory()
            from .v8_multi_ingress import V8MultiIngress
            if type(ingress) not in (V8SessionIngress, V8MultiIngress):
                raise ValueError()
            result = ingress.receive(raw, signature)
        except PermissionError:
            _log('V8_INGRESS_DENIED_AUTH')
            return response(start, '403 Forbidden', 'DENIED')
        except Exception as error:
            _log('V8_INGRESS_ERROR_' + type(error).__name__)
            return response(start, '503 Service Unavailable', 'NOT_COMMITTED')
        if result == 'DROPPED_INVALID':
            _log('V8_INGRESS_INVALID_NOT_COMMITTED')
            return response(start, '422 Unprocessable Entity', 'INVALID_NOT_COMMITTED')
        if result not in ('ENQUEUED', 'ALREADY_ENQUEUED'):
            _log('V8_INGRESS_NOT_COMMITTED_' + re.sub(r'[^A-Z0-9_]', '', str(result).upper())[:40])
            return response(start, '503 Service Unavailable', 'NOT_COMMITTED')
        if guard is not None:
            guard.remember_committed(raw)
        _log('V8_INGRESS_COMMITTED')
        return response(start, '200 OK', 'EVENT_COMMITTED')

    def _deny(self, code):
        if self.guard is None:
            _log(code)
            return
        for line in self.guard.rejection_log_lines(code):
            _log(line)


def build_session_ingress(env):
    if env.get('NEXUS_V8_MULTI_PATIENT') == 'YES':
        return build_multi_ingress(env)
    from .v8_session_store import V8SessionStore
    from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
    b = session_binding(env)
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    secret = env['NEXUS_V6_META_APP_SECRET'].encode('ascii')
    if len(key) != 32 or len(secret) < 32:
        raise PermissionError('Private session authentication required')
    store = V8SessionStore(lambda: connect_v6_write(env['NEXUS_V6_INGRESS_DATABASE_URL']),
        current_authority=lambda: env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES', enabled=True)
    intake_store = None
    if env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') == 'YES':
        from .v8_intake_store import V8IntakeStore
        intake_store = V8IntakeStore(lambda: connect_v6_write(env['NEXUS_V6_INGRESS_DATABASE_URL']),
            current_authority=lambda: env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES'
                and env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') == 'YES', enabled=True)
    native_receipts = None
    if env.get('NEXUS_V8_NATIVE_SCHEMA_READY') == 'YES':
        from .v8_native_receipts import NativeReceiptRouter
        native_receipts = NativeReceiptRouter(
            lambda: connect_v6_write(env['NEXUS_V6_INGRESS_DATABASE_URL']), binding=b, digest_key=key,
            enabled=True, authority=lambda: env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES'
                and env.get('NEXUS_V8_NATIVE_SCHEMA_READY') == 'YES')
    return V8SessionIngress(store=store, binding=b, app_secret=secret, digest_key=key,
                           intake_store=intake_store, native_receipts=native_receipts)


def build_session_application(env):
    enabled = (env.get('RENDER_SERVICE_ID') == RECEIVER
               and env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES')
    guard = None
    if enabled and env.get('NEXUS_V8_INGRESS_GUARD_ENABLED') == 'YES':
        from .v8_ingress_guard import build_ingress_guard
        guard = build_ingress_guard(env, app_secret=env['NEXUS_V6_META_APP_SECRET'].encode('ascii'),
            digest_key=base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True))
    return V8SessionApplication(factory=lambda: build_session_ingress(dict(env)),
        enabled=enabled, verify_token=env.get('NEXUS_V6_META_VERIFY_TOKEN') if enabled else None,
        guard=guard)
