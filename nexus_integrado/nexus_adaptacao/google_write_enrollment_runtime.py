"""Separate default-off WRITE enrollment factory; registry remains unmounted.

No certificates fetched, schema applied, credentials generated or policies
approved on construction. Host must explicitly supply reviewed current Google
certificates; the signed verifier enforces their validity during exchange.
Registering the distinct callback with Google, approving exact policy/ref rows,
private key custody/ACLs and deployment require separate human authorization.
"""
import base64
from datetime import datetime,timezone
import json

from .google_integration_runtime import _KeyProvider,bounded_flow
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
from .google_write_enrollment_http import GoogleWriteEnrollmentHTTP,CALLBACK


def build_write_enrollment_application(env,*,certificates=None,certificates_valid_until=None,
        connect=None,flow_factory=bounded_flow,clock=lambda:datetime.now(timezone.utc),enabled=False):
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
        required=('NEXUS_GOOGLE_ORIGIN','NEXUS_GOOGLE_CLIENT_ID','NEXUS_GOOGLE_CLIENT_SECRET',
                  'NEXUS_GOOGLE_ENCRYPTION_KEY_B64','NEXUS_GOOGLE_INDEX_KEY_B64',
                  'NEXUS_META_POSTGRES_DSN','NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON')
        if any(type(env.get(name)) is not str or not env[name] for name in required):raise ValueError()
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
        dsn=env['NEXUS_META_POSTGRES_DSN']
        if not dsn.startswith(('postgresql://','postgres://')):raise ValueError()
        if connect is None:
            def connect():
                import psycopg
                return psycopg.connect(dsn,sslmode='require',connect_timeout=5,autocommit=False,
                    options='-c statement_timeout=5000 -c lock_timeout=2000')
        if not callable(connect) or not callable(flow_factory) or not callable(clock):raise ValueError()
        cipher=EnvelopeCipher(_KeyProvider(key))
        sessions=PostgresOperatorLoginStore(connect,cipher,index_key=index)
        resolver=GoogleOAuthOperatorSessionResolver(origin=env['NEXUS_GOOGLE_ORIGIN'],
            load_session_by_digest=sessions.load_session_by_digest,clock=clock)
        client=GoogleWebClientSecret(env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],
            env['NEXUS_GOOGLE_ORIGIN']+CALLBACK)
        identity=GoogleIdentityVerifier(client_id=client.client_id,certificates=certificates,
            certificates_valid_until=certificates_valid_until,allowlist=frozenset(mappings))
        policies=PostgresWritePolicyRepository(connect,cipher,index_key=index,clock=clock)
        intents=PostgresWriteOAuthIntentStore(connect,cipher,index_key=index,clock=clock)
        vault=PostgresWriteCredentialVault(connect,cipher,index_key=index,clock=clock)
        cores={binding:GoogleWriteEnrollment(resolve_operator=resolver,policy_repository=policies,
            intent_store=intents,credential_vault=vault,client=client,identity_verifier=identity,
            flow_factory=flow_factory,clock=clock,scope=scope,enrollment_reference=reference,
            enabled=True,expected_binding=binding)
            for binding,(scope,reference) in mappings.items()}
        return GoogleWriteEnrollmentHTTP(origin=env['NEXUS_GOOGLE_ORIGIN'],resolve_operator=resolver,
                                         cores=cores,enabled=True)
    except Exception:
        raise ValueError('WRITE enrollment configuration unavailable') from None
