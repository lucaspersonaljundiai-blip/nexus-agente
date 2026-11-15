"""Opt-in, fixed-destination relay for the existing single-user TEST webhook.

Authenticates the original bytes and test recipient locally before forwarding
them unchanged. The destination authenticates them again. Never forwards browser
credentials, accepts a caller URL, follows redirects, retries or logs payloads.
"""
import http.client
import json
import re
import ssl
from .integration_envelope import inspect_signed_webhook
from .meta_webhook_application import PATH,MAX_BODY,_answer

ENABLE='NEXUS_TEST_SIGNED_RELAY_ENABLED'
SERVICE='srv-dbqgbnmi0phs73cjgfp0'
HOST='nexus-agenda-login-teste.onrender.com'


def inspect_solo_body(raw,signature,env):
    """Shared authenticated recipient restriction, including direct target calls."""
    secret=env.get('NEXUS_META_APP_SECRET','')
    sender=env.get('NEXUS_SOLO_TEST_RECIPIENT','')
    phone=env.get('NEXUS_META_TEST_PHONE_NUMBER_ID','')
    if type(secret) is not str or len(secret)<32 or not re.fullmatch('[0-9]{5,20}',sender):raise ValueError()
    routes=json.loads(env.get('NEXUS_META_CLINIC_PHONE_IDS_JSON',''))
    if routes!={'nexus-piloto':phone} or not re.fullmatch('[0-9]{5,40}',phone):raise ValueError()
    inspected=inspect_signed_webhook(raw,signature,app_secret=secret.encode(),clinic_phone_ids=routes)
    if inspected['clinic_id']!='nexus-piloto' or inspected['item_count']<1:raise PermissionError()
    payload=json.loads(raw)
    for entry in payload['entry']:
        for change in entry['changes']:
            value=change['value']
            if any(message.get('from')!=sender for message in value.get('messages',[])):raise PermissionError()
            if any(status.get('recipient_id')!=sender for status in value.get('statuses',[])):raise PermissionError()


def _forward(raw,signature):
    connection=http.client.HTTPSConnection(HOST,timeout=10,context=ssl.create_default_context())
    try:
        connection.request('POST',PATH,body=raw,headers={
            'Content-Type':'application/json','X-Hub-Signature-256':signature,
            'Content-Length':str(len(raw))})
        response=connection.getresponse()
        body=response.read(4097)
        # A redirect or unexpected body is not proof of delivery to the consumer.
        return response.status==200 and body==b'ok'
    finally:connection.close()


def application(environ,start_response,env):
    try:
        if (env.get(ENABLE)!='1' or env.get('RENDER_SERVICE_ID')!=SERVICE or
            env.get('NEXUS_FAMILY_CONSENT_ONLY_ENABLED') not in (None,'','0') or
            env.get('NEXUS_META_PROBE_ENABLED')!='1'):
            return _answer(start_response,'503 Service Unavailable',b'relay_unavailable')
        if (environ.get('PATH_INFO')!=PATH or environ.get('REQUEST_METHOD')!='POST' or
            environ.get('QUERY_STRING','') or environ.get('HTTP_TRANSFER_ENCODING')):
            return _answer(start_response,'400 Bad Request',b'bad_request')
        if environ.get('CONTENT_TYPE','').lower().strip() not in ('application/json','application/json; charset=utf-8'):
            return _answer(start_response,'415 Unsupported Media Type',b'unsupported_media_type')
        length=environ.get('CONTENT_LENGTH','')
        if type(length) is not str or not re.fullmatch('[0-9]{1,8}',length):
            return _answer(start_response,'411 Length Required',b'length_required')
        size=int(length)
        if not 0<size<=MAX_BODY:return _answer(start_response,'413 Content Too Large',b'payload_too_large')
        raw=environ['wsgi.input'].read(size)
        if type(raw) is not bytes or len(raw)!=size:raise ValueError()
        signature=environ.get('HTTP_X_HUB_SIGNATURE_256','')
        inspect_solo_body(raw,signature,env)
        if _forward(raw,signature) is not True:
            return _answer(start_response,'503 Service Unavailable',b'consumer_unconfirmed')
        return _answer(start_response,'200 OK',b'ok')
    except PermissionError:return _answer(start_response,'403 Forbidden',b'forbidden')
    except Exception:return _answer(start_response,'503 Service Unavailable',b'relay_unavailable')
