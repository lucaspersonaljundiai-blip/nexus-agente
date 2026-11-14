"""Default-off, one-owner test ingress. Never receives sending/Google secrets."""
import os

from . import owner_navigation_pilot as pilot
from .integration_envelope import inspect_signed_webhook
from .meta_webhook_application import PATH,HEALTH_PATH,_answer,application as technical_receive
from . import operator_whatsapp_send as operator

FLAG = 'NEXUS_OWNER_NAVIGATION_ENABLED'
SETTINGS = frozenset(('NEXUS_META_PROBE_ENABLED','NEXUS_META_VERIFY_TOKEN','NEXUS_META_APP_SECRET',
    'NEXUS_META_CLINIC_PHONE_IDS_JSON','NEXUS_META_TEST_PHONE_NUMBER_ID','NEXUS_META_ALLOWED_TEST_SENDER',
    'NEXUS_META_EVENT_DIGEST_KEY','NEXUS_META_POSTGRES_DSN','NEXUS_META_SANDBOX_ACK',FLAG))


def _configuration(env):
    pilot.require(not any(k.startswith('NEXUS_') and k not in SETTINGS for k in env))
    pilot.require(not any(k.startswith(('PILOT_','OPENAI_','GOOGLE_')) for k in env))
    pilot.require(all(env.get(k)=='1' for k in (FLAG,'NEXUS_META_PROBE_ENABLED','NEXUS_META_SANDBOX_ACK')))
    pilot.require(env.get('NEXUS_META_TEST_PHONE_NUMBER_ID')==operator.TEST_PHONE_ID)
    routes=__import__('json').loads(env['NEXUS_META_CLINIC_PHONE_IDS_JSON'],object_pairs_hook=operator._pairs)
    pilot.require(type(routes) is dict and len(routes)==1 and list(routes.values())==[operator.TEST_PHONE_ID])
    owner=env['NEXUS_META_ALLOWED_TEST_SENDER'];key=env['NEXUS_META_EVENT_DIGEST_KEY'].encode()
    pilot.require(type(owner) is str and operator._PHONE.fullmatch(owner) is not None and len(key)>=32)
    from psycopg.conninfo import make_conninfo
    dsn=make_conninfo(env['NEXUS_META_POSTGRES_DSN'],sslmode='require',require_auth='scram-sha-256')
    return dict(clinic=next(iter(routes)),owner=owner,key=key,routes=routes,
        secret=env['NEXUS_META_APP_SECRET'],dsn=dsn)


def build_application(*,environment,store_factory=None):
    """Production supplies only the strict receiver environment; tests inject DB."""
    def application(environ,start_response):
        path=environ.get('PATH_INFO')
        if path not in (PATH,HEALTH_PATH):return _answer(start_response,'404 Not Found',b'not_found')
        try:config=_configuration(environment())
        except Exception:return _answer(start_response,'503 Service Unavailable',b'configuration_unavailable')
        method=environ.get('REQUEST_METHOD')
        if path==HEALTH_PATH:
            return _answer(start_response,'200 OK',b'owner_test_receiver')
        if method=='GET':return technical_receive(environ,start_response)
        if method!='POST':return _answer(start_response,'405 Method Not Allowed',b'method_not_allowed')
        if environ.get('QUERY_STRING',''):return _answer(start_response,'400 Bad Request',b'bad_request')
        if environ.get('CONTENT_TYPE','').lower() not in ('application/json','application/json; charset=utf-8'):
            return _answer(start_response,'415 Unsupported Media Type',b'unsupported_media_type')
        length=environ.get('CONTENT_LENGTH','')
        if type(length) is not str or not length.isascii() or not length.isdecimal() or len(length)>8:
            return _answer(start_response,'411 Length Required',b'length_required')
        if not 0<int(length)<=256000:return _answer(start_response,'413 Content Too Large',b'bad_length')
        try:
            raw=environ['wsgi.input'].read(int(length));pilot.require(type(raw) is bytes and len(raw)==int(length))
            verified=inspect_signed_webhook(raw,environ.get('HTTP_X_HUB_SIGNATURE_256',''),
                app_secret=config['secret'].encode(),clinic_phone_ids=config['routes'])
            pilot.require(verified['clinic_id']==config['clinic'])
            event=pilot.parse(raw,owner=config['owner'],phone=operator.TEST_PHONE_ID)
        except Exception:return _answer(start_response,'403 Forbidden',b'event_not_authorized')
        if event['kind']=='status' or (event['input_kind']=='text' and event['body']=='NEXUS TESTE'):
            # Preserve the signed technical inbox and its status fingerprints.
            import io
            forwarded=dict(environ);forwarded['wsgi.input']=io.BytesIO(raw)
            return technical_receive(forwarded,start_response)
        try:
            if store_factory is None:
                import psycopg
                def connect():return psycopg.connect(config['dsn'],connect_timeout=5,options='-c statement_timeout=5000 -c lock_timeout=2000')
                store=pilot.OwnerNavigationStore(connect,clinic=config['clinic'],owner=config['owner'],key=config['key'])
            else:store=store_factory(config)
            store.ingest(raw,event)
        except pilot.Busy:return _answer(start_response,'503 Service Unavailable',b'reply_pending')
        except pilot.Unavailable:return _answer(start_response,'403 Forbidden',b'run_unavailable')
        except Exception:return _answer(start_response,'503 Service Unavailable',b'commit_unconfirmed')
        return _answer(start_response,'200 OK',b'ok')
    return application


application=build_application(environment=lambda:os.environ)
