"""Separate default-off WRITE enrollment factory and lazy host dispatcher.

No certificates fetched, schema applied, credentials generated or policies
approved on construction. Host must explicitly supply reviewed current Google
certificates; the signed verifier enforces their validity during exchange.
Registering the distinct callback with Google, approving exact policy/ref rows,
private key custody/ACLs and deployment require separate human authorization.
"""
import base64
from datetime import datetime,timezone,timedelta
from threading import Lock
from urllib.parse import urlsplit
import json

from .google_integration_runtime import _KeyProvider,bounded_flow,fetch_google_certificates
from .google_oauth_pg_storage import EnvelopeCipher,_unique_object
from .google_operator_login_pg import PostgresOperatorLoginStore
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_identity import GoogleIdentityVerifier
from .google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault
from .google_write_policy_pg import PostgresWritePolicyRepository
from .google_gate import CalendarScope
from .google_write_enrollment import GoogleWriteEnrollment
from .google_write_enrollment_http import GoogleWriteEnrollmentHTTP,CALLBACK,WRITE_ENROLLMENT_ROUTES,PAGE
from .google_write_enrollment_http import _reply
from .google_oauth_write_exchange import _aware


_REQUIRED_WRITE=('NEXUS_GOOGLE_ORIGIN','NEXUS_GOOGLE_CLIENT_ID','NEXUS_GOOGLE_CLIENT_SECRET',
                  'NEXUS_GOOGLE_ENCRYPTION_KEY_B64','NEXUS_GOOGLE_INDEX_KEY_B64',
                  'NEXUS_META_POSTGRES_DSN','NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON')


def _required(dsn_setting):
    if dsn_setting not in ('NEXUS_META_POSTGRES_DSN','NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN',
                           'NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN'):
        raise ValueError('Explicit WRITE database setting required')
    required = tuple(dsn_setting if name=='NEXUS_META_POSTGRES_DSN' else name for name in _REQUIRED_WRITE)
    if dsn_setting == 'NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN':
        required += ('NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN',)
    return required


def _configuration(env,dsn_setting='NEXUS_META_POSTGRES_DSN'):
    if any(type(env.get(name)) is not str or not env[name] for name in _required(dsn_setting)):raise ValueError()
    fields={'operator_id','clinic_id','calendar_id','google_account',
            'professional_id','unit_id','enrollment_reference'}
    rows=json.loads(env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'],object_pairs_hook=_unique_object)
    if (type(rows) is not list or not 1<=len(rows)<=100 or any(type(row) is not dict
            or set(row)!=fields or any(type(value) is not str or not 1<=len(value)<=250
                or any(not 33<=ord(c)<=126 for c in value) for value in row.values()) for row in rows)):
        raise ValueError()
    mappings={};references=set()
    for row in rows:
        key=tuple(row[name] for name in ('operator_id','clinic_id','calendar_id','google_account'))
        if key in mappings or row['enrollment_reference'] in references:raise ValueError()
        mappings[key]=(CalendarScope(row['calendar_id'],row['professional_id'],row['unit_id']),row['enrollment_reference'])
        references.add(row['enrollment_reference'])
    key=base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'],validate=True)
    index=base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'],validate=True)
    if len(key)!=32 or len(index)!=32 or key==index:raise ValueError()
    dsn=env[dsn_setting]
    if not dsn.startswith(('postgresql://','postgres://')):raise ValueError()
    if dsn_setting=='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN':
        from psycopg.conninfo import conninfo_to_dict
        if conninfo_to_dict(dsn).get('user')!='nexus_pilot_runtime_v1':raise ValueError()
    if dsn_setting == 'NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN':
        from .v6_google_write_connection import validate_v6_write_dsn
        validate_v6_write_dsn(dsn)
        from psycopg.conninfo import conninfo_to_dict
        if conninfo_to_dict(env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']).get('user') != 'nexus_pilot_runtime_v1':
            raise ValueError()
    origin=env['NEXUS_GOOGLE_ORIGIN'];parsed=urlsplit(origin)
    if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in (None,443) or parsed.path or parsed.query or parsed.fragment
            or any(not 33<=ord(c)<=126 for c in origin) or '\\' in origin):raise ValueError()
    GoogleWebClientSecret(env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],origin+CALLBACK)
    return mappings,key,index,dsn


def build_write_enrollment_application(env,*,certificates=None,certificates_valid_until=None,
        connect=None,flow_factory=bounded_flow,clock=lambda:datetime.now(timezone.utc),enabled=False,
        dsn_setting="NEXUS_META_POSTGRES_DSN"):
    """Two explicit gates, independent of readonly/link/CREATE enablement.

    NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON is an administrator-owned list of exact
    operator_id/clinic_id/calendar_id/google_account/professional_id/unit_id/
    enrollment_reference objects. It is configuration, not policy or consent.
    No request may select IDs/scopes/references. Each authenticated four-way
    binding maps to exactly one server-approved enrollment; duplicates fail.
    Connection must use fresh exclusive bounded transactions and SELECT-only
    policy access, never an administrative/migration role. No default fixture.
    """
    try:
        if (enabled is not True or env.get('NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED')!='1'):
            raise ValueError()
        mappings,key,index,dsn=_configuration(env,dsn_setting)
        v6 = dsn_setting == 'NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN'
        if connect is None and v6:
            from .v6_google_write_connection import connect_v6_write
            def connect():
                return connect_v6_write(dsn)
        if connect is None:
            def connect():
                from .google_service_scram_pg import connect_service
                return connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,
                    options='-c statement_timeout=5000 -c lock_timeout=2000')
        if not callable(connect) or not callable(flow_factory) or not callable(clock):raise ValueError()
        cipher=EnvelopeCipher(_KeyProvider(key))
        session_connect = connect
        if v6:
            session_dsn = env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
            def session_connect():
                from .google_service_scram_pg import connect_service
                return connect_service(session_dsn,sslmode='require',connect_timeout=5,autocommit=False,
                    options='-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=2000')
        sessions=PostgresOperatorLoginStore(session_connect,cipher,index_key=index)
        resolver=GoogleOAuthOperatorSessionResolver(origin=env['NEXUS_GOOGLE_ORIGIN'],
            load_session_by_digest=sessions.load_session_by_digest,clock=clock)
        client=GoogleWebClientSecret(env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],
            env['NEXUS_GOOGLE_ORIGIN']+CALLBACK)
        identity=GoogleIdentityVerifier(client_id=client.client_id,certificates=certificates,
            certificates_valid_until=certificates_valid_until,allowlist=frozenset(mappings))
        policies=PostgresWritePolicyRepository(connect,cipher,index_key=index,clock=clock,
            storage_profile='v6-isolated-v1' if v6 else 'legacy-v1')
        intents=PostgresWriteOAuthIntentStore(connect,cipher,index_key=index,clock=clock,
            storage_profile='v6-isolated-v1' if v6 else 'legacy-v1')
        vault=PostgresWriteCredentialVault(connect,cipher,index_key=index,clock=clock,
            storage_profile='v6-isolated-v1' if v6 else 'legacy-v1')
        cores={binding:GoogleWriteEnrollment(resolve_operator=resolver,policy_repository=policies,
            intent_store=intents,credential_vault=vault,client=client,identity_verifier=identity,
            flow_factory=flow_factory,clock=clock,scope=scope,enrollment_reference=reference,
            enabled=True,expected_binding=binding)
            for binding,(scope,reference) in mappings.items()}
        return GoogleWriteEnrollmentHTTP(origin=env['NEXUS_GOOGLE_ORIGIN'],resolve_operator=resolver,
                                         cores=cores,enabled=True)
    except Exception:
        raise ValueError('WRITE enrollment configuration unavailable') from None


class GoogleWriteEnrollmentRuntime:
    """Per-request gate/config snapshot, bounded fresh certificate cache only.

    No effects on import/construction. Cache contains no policy/session snapshot;
    actual repositories are re-read by the core. Configuration changes invalidate
    the app, including changes during certificate fetch/build. No retries after
    application execution. This is not deployment or an instantaneous cancellation
    mechanism for an already in-flight authorized request.
    """
    def __init__(self,env,*,cert_fetch=fetch_google_certificates,
                 builder=build_write_enrollment_application,clock=lambda:datetime.now(timezone.utc),
                 dsn_setting="NEXUS_META_POSTGRES_DSN",connect=None):
        if not all(callable(dep) for dep in (cert_fetch,builder,clock)):
            raise ValueError('Explicit WRITE runtime dependencies required')
        _required(dsn_setting)
        if connect is not None and not callable(connect):raise ValueError()
        self._dsn_setting,self._connect=dsn_setting,connect
        self.env,self._fetch,self._builder,self._clock=env,cert_fetch,builder,clock
        self._lock=Lock();self._app=None;self._snapshot=None;self._expires=None;self._last=None
    def __repr__(self):return 'GoogleWriteEnrollmentRuntime(<private configuration>)'
    def _settings(self):
        return {name:self.env.get(name) for name in (*_required(self._dsn_setting),'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED')}
    def __call__(self,environ,start_response):
        prepared=[]
        def prepare(status,headers):prepared.append((status,headers))
        try:
            body=self._handle(environ,prepare)
            if len(prepared)!=1:raise ValueError()
        except Exception:
            prepared=[]
            body=_reply(prepare,'503 Service Unavailable',{'error':'write_enrollment_host_unavailable'})
        start_response(*prepared[0]);return body
    def _handle(self,e,start):
        if self.env.get('NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED')!='1':
            return _reply(start,'503 Service Unavailable',{'error':'write_enrollment_disabled'})
        path=e.get('PATH_INFO')
        if path not in WRITE_ENROLLMENT_ROUTES:
            return _reply(start,'404 Not Found',{'error':'not_found'})
        if e.get('REQUEST_METHOD')!=WRITE_ENROLLMENT_ROUTES[path]:
            return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        settings=self._settings();_configuration(settings,self._dsn_setting)
        origin=settings['NEXUS_GOOGLE_ORIGIN']
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(origin).netloc
                or e.get('HTTP_ORIGIN') not in (None,origin)
                or (WRITE_ENROLLMENT_ROUTES[path]=='POST' and e.get('HTTP_ORIGIN')!=origin)):
            return _reply(start,'400 Bad Request',{'error':'invalid_origin'})
        query=e.get('QUERY_STRING','')
        if (e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0')
                or type(query) is not str or len(query)>8192 or (path!=CALLBACK and query)):
            return _reply(start,'400 Bad Request',{'error':'invalid_write_request'})
        with self._lock:
            if self._settings()!=settings:raise ValueError()
            now=_aware(self._clock())
            if self._last is not None and now<self._last:raise ValueError()
            if self._app is None or self._snapshot!=settings or now>=self._expires:
                self._app=None;self._snapshot=None;self._expires=None
                certificates,expires=self._fetch(now)
                fresh=_aware(self._clock());expires=_aware(expires)
                if fresh<now or fresh>=expires or self._settings()!=settings:raise ValueError()
                expires=min(expires,fresh+timedelta(minutes=5))
                app=self._builder(dict(settings),certificates=certificates,
                    certificates_valid_until=expires,clock=self._clock,enabled=True,
                    dsn_setting=self._dsn_setting,connect=self._connect)
                after=_aware(self._clock())
                if (not callable(app) or after<fresh or after>=expires
                        or self._settings()!=settings):raise ValueError()
                self._app,self._snapshot,self._expires=app,dict(settings),expires
                now=after
            self._last=now;app=self._app
        if self._settings()!=settings:raise ValueError()
        # No retry or error fallback to a different app after this call starts.
        return app(e,start)
