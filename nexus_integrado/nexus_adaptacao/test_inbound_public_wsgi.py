"""Restricted public test inbox; explicit exclusive single-user consent intake.

No Calendar, sender, worker, registration or supervisor capability.
"""
import os
from . import test_signed_webhook_relay as relay
from urllib.parse import quote
from .meta_webhook_application import HEALTH_PATH, PATH, _answer, application as receive
from . import family_consent_only as consent
_INBOX_SETTINGS=frozenset({
 'NEXUS_META_PROBE_ENABLED','NEXUS_META_VERIFY_TOKEN','NEXUS_META_APP_SECRET',
 'NEXUS_META_CLINIC_PHONE_IDS_JSON','NEXUS_META_TEST_PHONE_NUMBER_ID',
 'NEXUS_META_ALLOWED_TEST_SENDER','NEXUS_META_EVENT_DIGEST_KEY',
 'NEXUS_META_POSTGRES_DSN','NEXUS_META_SANDBOX_ACK',
 consent.ENABLE,consent.OPEN,consent.CLOSE,'NEXUS_FAMILY_CONSENT_PROFILE','NEXUS_META_RUNTIME_PASSWORD',relay.ENABLE,'NEXUS_SOLO_TEST_RECIPIENT'})

def runtime_environment(source):
    env=dict(source)
    if env.get('NEXUS_FAMILY_CONSENT_PROFILE')=='solo-current-v1':
        password=env.pop('NEXUS_META_RUNTIME_PASSWORD',None)
        if type(password) is not str or not 32<=len(password)<=256 or any(ord(c)<33 or ord(c)>126 for c in password):raise ValueError('Restricted runtime credential unavailable')
        env['NEXUS_META_POSTGRES_DSN']='postgresql://nexus_pilot_runtime_v1:'+quote(password,safe='')+'@dpg-dbqggalbedkc73dhkn30-a/nexus_whatsapp_inbox_teste?sslmode=require'
    return env

def application(environ,start_response):
    path=environ.get('PATH_INFO')
    if path not in (PATH,HEALTH_PATH):return _answer(start_response,'404 Not Found',b'not_found')
    if any(k.startswith('NEXUS_') and k not in _INBOX_SETTINGS for k in os.environ):
        return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
    mode=os.environ.get(consent.ENABLE)
    if mode not in (None,'','0','1'):return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
    relay_mode=os.environ.get(relay.ENABLE)
    if relay_mode not in (None,'','0','1'):return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
    if relay_mode=='1':
        if mode=='1':return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
        if path==PATH and environ.get('REQUEST_METHOD')=='POST':
            return relay.application(environ,start_response,os.environ)
    if mode=='1' and path==PATH and environ.get('REQUEST_METHOD')=='POST':
        if os.environ.get('NEXUS_FAMILY_CONSENT_PROFILE')!='solo-current-v1':
            return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
        try:env=runtime_environment(os.environ)
        except Exception:return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
        return consent.application(environ,start_response,env)
    return receive(environ,start_response)
