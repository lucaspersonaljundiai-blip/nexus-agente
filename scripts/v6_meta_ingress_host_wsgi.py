"""V6-only Meta ingress. No SEND, Calendar, START, migration or public admin.

GET verification is independent from the separately enabled durable click path.
Only a committed selection/confirmation (or exact replay) receives HTTP 200.
Deploy with access logging disabled because Meta verification queries are secret.
"""
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
import re
from urllib.parse import parse_qsl

SERVICE = 'srv-dbt3p661egvs73fb8q7g'
HOST = 'nexus-v6-standby-teste.onrender.com'
PATH = '/webhooks/whatsapp/v6'
MAX_BODY = 32768
ACK = frozenset(('SELECTED', 'SELECTION_REPLAY', 'CONFIRMED_CLICK', 'CONFIRMATION_REPLAY'))


def build_ingress(env):
    from .v6_signed_ingress import V6SignedIngress
    from .v6_pg_offer_store import V6PgOfferStore
    from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write, validate_v6_write_dsn
    def unique(pairs):
        if len(dict(pairs)) != len(pairs): raise ValueError()
        return dict(pairs)
    binding = json.loads(env['NEXUS_V6_INGRESS_BINDING_JSON'], object_pairs_hook=unique)
    if (type(binding) is not dict or set(binding) != {'run_id','clinic_id','sender','phone_id','offer_ref'}
            or any(type(v) is not str or not 1 <= len(v) <= 128 for v in binding.values())):
        raise ValueError()
    if not re.fullmatch(r'[1-9][0-9]{9,14}', binding['sender']): raise ValueError()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', binding['offer_ref']): raise ValueError()
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    if len(key) != 32: raise ValueError()
    dsn = env['NEXUS_V6_INGRESS_DATABASE_URL']
    validate_v6_write_dsn(dsn)
    sender_digest = hmac.new(key, ('sender\0'+binding['clinic_id']+'\0'+binding['sender']).encode(), hashlib.sha256).hexdigest()
    offers = V6PgOfferStore(lambda:connect_v6_write(dsn), run_id=binding['run_id'],
        clinic_id=binding['clinic_id'], sender_digest=sender_digest)
    return V6SignedIngress(offers=offers, app_secret=env['NEXUS_V6_META_APP_SECRET'].encode('ascii'),
        clinic_phone_ids={binding['clinic_id']:binding['phone_id']}, test_phone_number_id=binding['phone_id'],
        allowed_sender=binding['sender'], digest_key=key, enabled=True), binding['offer_ref']


def reply(start, status, body):
    body = body.encode('ascii')
    start(status, [('Content-Type','text/plain; charset=ascii'),('Content-Length',str(len(body))),
                  ('Cache-Control','no-store'),('Referrer-Policy','no-referrer')])
    return [body]


class V6MetaWebhookApplication:
    def __init__(self, env, *, ingress_factory=build_ingress):
        self.env, self.factory = env, ingress_factory

    def __call__(self, e, start):
        if e.get('PATH_INFO') == '/privacidade':
            from .v6_public_privacy import privacy_response
            return privacy_response(self.env,e,start)
        if e.get('PATH_INFO') == '/healthz' and e.get('REQUEST_METHOD') == 'GET':
            return reply(start, '200 OK', 'V6_INGRESS_NOT_E2E')
        if e.get('PATH_INFO') != PATH: return reply(start, '404 Not Found', 'NOT_FOUND')
        if (self.env.get('NEXUS_V6_META_INGRESS_ENABLED') != 'YES'
                or self.env.get('RENDER_SERVICE_ID') != SERVICE
                or e.get('HTTP_HOST') != HOST or e.get('wsgi.url_scheme') != 'https'):
            reason = ('FLAG' if self.env.get('NEXUS_V6_META_INGRESS_ENABLED') != 'YES'
                      else 'SERVICE' if self.env.get('RENDER_SERVICE_ID') != SERVICE
                      else 'HOST' if e.get('HTTP_HOST') != HOST else 'SCHEME')
            logging.getLogger(__name__).warning('V6_META_GATE_DENIED_%s', reason)
            return reply(start, '503 Service Unavailable', 'DISABLED')
        method = e.get('REQUEST_METHOD')
        if method == 'GET':
            stage = 'FRAME'
            try:
                raw = e.get('QUERY_STRING','')
                if len(raw)>1024 or e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0'): raise ValueError()
                pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
                q = dict(pairs)
                stage = 'KEYS'
                if len(q)!=len(pairs):
                    stage = 'DUPLICATE_KEYS'
                    raise ValueError()
                expected_keys = {'hub.mode','hub.verify_token','hub.challenge'}
                # Meta may append optional verification parameters. They are
                # ignored, never reflected or used for authorization. Required
                # fields and uniqueness remain mandatory.
                if not expected_keys.issubset(q):
                    # Fixed bitmask only: missing required parameters and
                    # presence of extras, never their names or values.
                    mask = sum(bit for name,bit in (('hub.mode',1),('hub.verify_token',2),('hub.challenge',4)) if name not in q)
                    mask += 8 if set(q)-expected_keys else 0
                    logging.getLogger(__name__).warning('V6_META_VERIFY_KEYS_MASK_%d', mask)
                    raise ValueError()
                token = self.env.get('NEXUS_V6_META_VERIFY_TOKEN','')
                stage = 'CONFIG'
                if not 32<=len(token)<=128 or not token.isascii(): raise ValueError()
                stage = 'MODE'
                if q['hub.mode']!='subscribe': raise ValueError()
                stage = 'CHALLENGE'
                # Meta defines the challenge as a random string, not a number.
                # Keep a bounded printable-ASCII body; authentication remains
                # the exact verify-token comparison below.
                if not re.fullmatch(r'[\x21-\x7e]{1,256}',q['hub.challenge']): raise ValueError()
                stage = 'TOKEN'
                if not hmac.compare_digest(token,q['hub.verify_token']): raise ValueError()
                logging.getLogger(__name__).warning('V6_META_VERIFY_OK')
                return reply(start, '200 OK', q['hub.challenge'])
            except Exception:
                # Only fixed category names; never log request data or exceptions.
                logging.getLogger(__name__).warning('V6_META_VERIFY_DENIED_%s', stage)
                return reply(start, '403 Forbidden', 'DENIED')
        if method != 'POST': return reply(start, '405 Method Not Allowed', 'METHOD_DENIED')
        if self.env.get('NEXUS_V6_META_CLICKS_ENABLED') != 'YES':
            return reply(start, '503 Service Unavailable', 'CLICKS_DISABLED')
        try:
            if (e.get('QUERY_STRING') or e.get('HTTP_TRANSFER_ENCODING')
                    or e.get('CONTENT_TYPE','').lower() not in ('application/json','application/json; charset=utf-8')): raise ValueError()
            size = e.get('CONTENT_LENGTH','')
            if not re.fullmatch(r'[0-9]{1,5}',size) or not 1<=int(size)<=MAX_BODY: raise ValueError()
            secret = self.env.get('NEXUS_V6_META_APP_SECRET','').encode('ascii')
            signature = e.get('HTTP_X_HUB_SIGNATURE_256','')
            if len(secret)<32 or not re.fullmatch(r'sha256=[0-9a-f]{64}',signature): raise ValueError()
            raw = e['wsgi.input'].read(int(size))
            if type(raw) is not bytes or len(raw)!=int(size): raise ValueError()
            expected = 'sha256='+hmac.new(secret,raw,hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected,signature): raise ValueError()
        except Exception: return reply(start, '403 Forbidden', 'DENIED')
        from .v6_meta_status_intake import classify_status
        status = classify_status(raw, binding_json=self.env.get('NEXUS_V6_INGRESS_BINDING_JSON',''))
        if status is True:
            if self.env.get('NEXUS_V6_META_STATUS_AUDIT_ENABLED') == 'YES':
                try:
                    from .v6_meta_status_intake import audit_records
                    key = base64.b64decode(self.env.get('NEXUS_V6_INGRESS_DIGEST_KEY_B64',''), validate=True)
                    for state, digest, codes in audit_records(raw,
                            binding_json=self.env.get('NEXUS_V6_INGRESS_BINDING_JSON',''), digest_key=key):
                        logging.getLogger(__name__).warning(
                            'V6_META_STATUS_%s RECEIPT=%s CODES=%s', state, digest,
                            ','.join(str(code) for code in codes) or 'NONE')
                except Exception:
                    logging.getLogger(__name__).warning('V6_META_STATUS_AUDIT_UNAVAILABLE')
            return reply(start, '200 OK', 'STATUS_IGNORED_NO_OPERATION')
        if status is False:
            return reply(start, '403 Forbidden', 'DENIED')
        # No effects are retried if persistence or response transport is uncertain.
        try:
            ingress, ref = self.factory(dict(self.env))
            result = ingress.receive(raw, signature, offer_ref=ref, now=datetime.now(timezone.utc))
        except Exception: return reply(start, '503 Service Unavailable', 'NOT_COMMITTED')
        if result not in ACK: return reply(start, '503 Service Unavailable', 'NOT_COMMITTED')
        return reply(start, '200 OK', 'EVENT_COMMITTED')


application = V6MetaWebhookApplication(os.environ)
