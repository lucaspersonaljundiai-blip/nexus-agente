"""Restricted public test inbox; explicit exclusive single-user consent intake.

No Calendar, sender, worker, registration or supervisor capability.
"""
import os
from .meta_webhook_application import HEALTH_PATH, PATH, _answer, application as receive
from . import family_consent_only as consent
_INBOX_SETTINGS=frozenset({
 'NEXUS_META_PROBE_ENABLED','NEXUS_META_VERIFY_TOKEN','NEXUS_META_APP_SECRET',
 'NEXUS_META_CLINIC_PHONE_IDS_JSON','NEXUS_META_TEST_PHONE_NUMBER_ID',
 'NEXUS_META_ALLOWED_TEST_SENDER','NEXUS_META_EVENT_DIGEST_KEY',
 'NEXUS_META_POSTGRES_DSN','NEXUS_META_SANDBOX_ACK',
 consent.ENABLE,consent.OPEN,consent.CLOSE,'NEXUS_FAMILY_CONSENT_PROFILE'})

def application(environ,start_response):
    path=environ.get('PATH_INFO')
    if path not in (PATH,HEALTH_PATH):return _answer(start_response,'404 Not Found',b'not_found')
    if any(k.startswith('NEXUS_') and k not in _INBOX_SETTINGS for k in os.environ):
        return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
    mode=os.environ.get(consent.ENABLE)
    if mode not in (None,'','0','1'):return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
    if mode=='1' and path==PATH and environ.get('REQUEST_METHOD')=='POST':
        if os.environ.get('NEXUS_FAMILY_CONSENT_PROFILE')!='solo-current-v1':
            return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
        return consent.application(environ,start_response,os.environ)
    return receive(environ,start_response)
