"""Injectable V7 questionnaire endpoint. No default live mount or startup.

The private host injects an already-bound PostgreSQL store and credentials.
HTTP 200 follows a committed inbox/transition only. No send, booking, migration
or conversation provisioning is ever performed by a patient webhook.
"""
import re
import hmac
import json
import logging
from datetime import datetime, timezone
from urllib.parse import parse_qsl
from .v7_pg_conversation import V7PgConversation
from .nexus2_whatsapp import PilotMetaBinding


class V7QuestionnaireIngress:
    def __init__(self, *, store, app_secret, phone_id, sender,
                 booking_ingress=None, offer_ref=None, meta_binding=None):
        if (type(store) is not V7PgConversation or type(app_secret) is not bytes
                or len(app_secret) < 32 or type(phone_id) is not str
                or not re.fullmatch(r'[0-9]{5,40}', phone_id)
                or type(sender) is not str or not re.fullmatch(r'[0-9]{10,15}', sender)):
            raise ValueError('Trusted V7 ingress binding required')
        self.store, self.secret, self.phone, self.sender = store, app_secret, phone_id, sender
        if meta_binding is not None and (
                type(meta_binding) is not PilotMetaBinding
                or (phone_id, sender) != (meta_binding.phone_id, meta_binding.recipient)):
            raise ValueError('Exact configured Meta pilot binding required')
        self.meta_binding = meta_binding
        if booking_ingress is not None:
            from .v6_signed_ingress import V6SignedIngress
            if (type(booking_ingress) is not V6SignedIngress
                    or booking_ingress._offers._binding != store.binding
                    or booking_ingress._secret != app_secret
                    or booking_ingress._key != store.key
                    or booking_ingress._sender != sender
                    or type(offer_ref) is not str
                    or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',offer_ref)):
                raise ValueError('Exact V7 booking ingress required')
        self.booking, self.offer_ref = booking_ingress, offer_ref

    def receive(self, raw, signature):
        from nexus_integrado.nexus_adaptacao.integration_envelope import inspect_signed_webhook
        from .v6_meta_status_intake import WABA, audio_delivery_records, classify_status
        waba_id = self.meta_binding.waba_id if self.meta_binding else WABA
        try:
            inspect_signed_webhook(raw,signature,app_secret=self.secret,
                                  clinic_phone_ids={self.store.binding[1]:self.phone})
            if self.meta_binding and any(entry.get('id') != waba_id for entry in json.loads(raw)['entry']):
                return 'DENIED'
        except Exception:
            return 'DENIED'
        if self.store.audio_first:
            try:
                observations = audio_delivery_records(raw, phone=self.phone, sender=self.sender, waba_id=waba_id)
            except (TypeError, ValueError, KeyError):
                logging.getLogger(__name__).warning('NIA_V8_STATUS_REJECTED')
                return 'DENIED'
            if observations is not None:
                if not observations:
                    return 'STATUS_IGNORED_NO_OPERATION'
                return self.store.record_audio_delivery(observations)
        status = classify_status(raw,binding_json=json.dumps(dict(
            run_id=self.store.binding[0],clinic_id=self.store.binding[1],
            sender=self.sender,phone_id=self.phone,offer_ref=self.offer_ref)),waba_id=waba_id)
        if status is True:
            return 'STATUS_IGNORED_NO_OPERATION'
        if status is False:
            return 'DENIED'
        result = self.store.receive(raw, signature, app_secret=self.secret,
                                    phone_id=self.phone, sender=self.sender)
        if result in ('ANSWER_COMMITTED','ANSWER_REPLAY','GREETING_COMMITTED','GREETING_REPLAY',
                      'VOICE_QUEUED','VOICE_REPLAY','VOICE_IGNORED','VOICE_FALLBACK_COMMITTED',
                      'VOICE_FALLBACK_REPLAY') or self.booking is None:
            return result
        # Existing booking buttons cannot skip the questionnaire, even when
        # supplied with a correctly signed Meta envelope.
        try:
            if not self.store.snapshot().ready:
                return 'DENIED'
            return self.booking.receive(raw,signature,offer_ref=self.offer_ref,
                                         now=datetime.now(timezone.utc))
        except Exception:
            return 'NOT_COMMITTED'


def response(start, status, body):
    data = body.encode('ascii')
    start(status, [('Content-Type','text/plain; charset=ascii'),
                   ('Content-Length',str(len(data))), ('Cache-Control','no-store')])
    return [data]


class V7QuestionnaireApplication:
    def __init__(self, *, ingress_factory, host, path='/webhooks/whatsapp/v7', enabled=False,
                 verify_token=None):
        if (not callable(ingress_factory) or type(enabled) is not bool
                or type(host) is not str or not re.fullmatch(r'[a-z0-9.-]{1,253}', host)
                or path != '/webhooks/whatsapp/v7'):
            raise ValueError('Explicit V7 host binding required')
        self.factory, self.host, self.path, self.enabled = ingress_factory, host, path, enabled
        if verify_token is not None and (type(verify_token) is not str
                or not 32 <= len(verify_token) <= 128 or not verify_token.isascii()):
            raise ValueError('Private verification token required')
        self.verify_token = verify_token

    def __call__(self, environ, start):
        if environ.get('PATH_INFO') != self.path:
            return response(start, '404 Not Found', 'NOT_FOUND')
        if (not self.enabled or environ.get('HTTP_HOST') != self.host
                or environ.get('wsgi.url_scheme') != 'https'):
            return response(start, '503 Service Unavailable', 'DISABLED')
        if environ.get('REQUEST_METHOD') == 'GET':
            try:
                raw = environ.get('QUERY_STRING','')
                if (self.verify_token is None or len(raw)>1024
                        or environ.get('HTTP_TRANSFER_ENCODING')
                        or environ.get('CONTENT_LENGTH','0') not in ('','0')):
                    raise ValueError()
                pairs = parse_qsl(raw,keep_blank_values=True,strict_parsing=True)
                query = dict(pairs)
                if (len(query)!=len(pairs) or query.get('hub.mode')!='subscribe'
                        or not hmac.compare_digest(query.get('hub.verify_token',''),self.verify_token)
                        or not re.fullmatch(r'[\x21-\x7e]{1,256}',query.get('hub.challenge',''))):
                    raise ValueError()
                return response(start,'200 OK',query['hub.challenge'])
            except Exception:
                return response(start,'403 Forbidden','DENIED')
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
        if result not in ('ANSWER_COMMITTED','ANSWER_REPLAY','GREETING_COMMITTED','GREETING_REPLAY',
                           'VOICE_QUEUED','VOICE_REPLAY','VOICE_IGNORED',
                           'VOICE_FALLBACK_COMMITTED','VOICE_FALLBACK_REPLAY',
                           'SELECTED','SELECTION_REPLAY',
                           'CONFIRMED_CLICK','CONFIRMATION_REPLAY','STATUS_IGNORED_NO_OPERATION',
                           'STATUS_COMMITTED'):
            return response(start, '503 Service Unavailable', 'NOT_COMMITTED')
        return response(start, '200 OK', 'EVENT_COMMITTED')


def build_ingress(env):
    import base64
    import hashlib
    from .v6_pg_offer_store import V6PgOfferStore
    from .v6_signed_ingress import V6SignedIngress
    from nexus_integrado.nexus_adaptacao.integration_envelope import _reject_duplicate_json_fields
    from nexus_integrado.nexus_adaptacao.v6_google_write_connection import (
        connect_v6_write, validate_v6_write_dsn,
    )
    meta = PilotMetaBinding.from_env(env)
    binding = json.loads(env['NEXUS_V6_INGRESS_BINDING_JSON'],object_pairs_hook=_reject_duplicate_json_fields)
    if (type(binding) is not dict
            or set(binding)!={'run_id','clinic_id','sender','phone_id','offer_ref'}
            or any(type(v) is not str or not 1<=len(v)<=128 for v in binding.values())):
        raise ValueError('Exact private V7 binding required')
    if meta and (binding['phone_id'], binding['sender']) != (meta.phone_id, meta.recipient):
        raise ValueError('Configured Meta line does not match ingress binding')
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'],validate=True)
    if len(key)!=32:
        raise ValueError('Private V7 key required')
    dsn = env['NEXUS_V6_INGRESS_DATABASE_URL']
    validate_v6_write_dsn(dsn)
    connect = lambda:connect_v6_write(dsn)
    sender_digest = hmac.new(key,('sender\0'+binding['clinic_id']+'\0'+binding['sender']).encode(),
                             hashlib.sha256).hexdigest()
    secret = env['NEXUS_META_APP_SECRET' if meta else 'NEXUS_V6_META_APP_SECRET'].encode('ascii')
    store = V7PgConversation(connect,run_id=binding['run_id'],clinic_id=binding['clinic_id'],
        sender_digest=sender_digest,digest_key=key,
        current_authority=lambda:env.get('NEXUS_V7_META_INGRESS_ENABLED')=='YES',enabled=True)
    offers = V6PgOfferStore(connect,run_id=binding['run_id'],clinic_id=binding['clinic_id'],
                            sender_digest=sender_digest)
    booking = V6SignedIngress(offers=offers,app_secret=secret,
        clinic_phone_ids={binding['clinic_id']:binding['phone_id']},
        test_phone_number_id=binding['phone_id'],allowed_sender=binding['sender'],digest_key=key,enabled=True)
    return V7QuestionnaireIngress(store=store,app_secret=secret,phone_id=binding['phone_id'],
                                   sender=binding['sender'],booking_ingress=booking,
                                   offer_ref=binding['offer_ref'],meta_binding=meta)


def build_application(env):
    try:
        meta = PilotMetaBinding.from_env(env)
    except PermissionError:
        return V7QuestionnaireApplication(ingress_factory=lambda:build_ingress(env),
                                          host='localhost', enabled=False)
    host = meta.host if meta else 'nexus-v6-standby-teste.onrender.com'
    expected_service = env.get('NEXUS_META_INGRESS_SERVICE_ID') if meta else 'srv-dbt3p661egvs73fb8q7g'
    verify_token = env.get('NEXUS_META_VERIFY_TOKEN' if meta else 'NEXUS_V6_META_VERIFY_TOKEN')
    pilot_ready = (not meta or (isinstance(expected_service, str)
                   and re.fullmatch(r'srv-[a-z0-9]{8,40}', expected_service) is not None
                   and re.fullmatch(r'[!-~]{32,128}', verify_token or '') is not None
                   and re.fullmatch(r'[!-~]{32,128}', env.get('NEXUS_META_APP_SECRET', '')) is not None))
    enabled = (env.get('NEXUS_V7_META_INGRESS_ENABLED')=='YES'
               and pilot_ready and env.get('RENDER_SERVICE_ID')==expected_service)
    return V7QuestionnaireApplication(ingress_factory=lambda:build_ingress(dict(env)),
        host=host,enabled=enabled,verify_token=verify_token if enabled else None)
