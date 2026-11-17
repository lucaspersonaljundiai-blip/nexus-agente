"""Access-only V6 credential/policy preflight. No refresh, START or CREATE.

Explicit operator command reads the isolated V6 vault through its restricted
role. It prints only fixed readiness categories, never configuration or tokens.
Temporary crypto keys and binding config must be removed after the check.
"""
import base64
from datetime import datetime, timezone, timedelta
import json
import os


def configuration(env):
    def unique(pairs):
        if len(dict(pairs))!=len(pairs):raise ValueError()
        return dict(pairs)
    rows=json.loads(env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'],object_pairs_hook=unique)
    names={'operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id','enrollment_reference'}
    if (type(rows) is not list or len(rows)!=1 or type(rows[0]) is not dict or set(rows[0])!=names
            or any(type(v) is not str or not 1<=len(v)<=250 or any(not 33<=ord(c)<=126 for c in v) for v in rows[0].values())):
        raise ValueError()
    if rows[0]['calendar_id'].lower() in ('primary','default','personal','principal'):raise ValueError()
    keys=[base64.b64decode(env[n],validate=True) for n in ('NEXUS_GOOGLE_ENCRYPTION_KEY_B64','NEXUS_GOOGLE_INDEX_KEY_B64')]
    if any(len(k)!=32 for k in keys) or keys[0]==keys[1]:raise ValueError()
    return rows[0],keys


def inspect(binding, vault, policies, *, now):
    """Trusted V6 dependencies only; this result never authorizes execution."""
    deadline=now+timedelta(seconds=30)
    fields={k:binding[k] for k in ('operator_id','clinic_id','calendar_id','google_account')}
    try:
        credential=vault._load_access_binding(fields,deadline)
    except Exception:
        return 'V6_CREDENTIAL_UNAVAILABLE_OR_EXPIRED'
    try:
        policy=policies._load_binding({**fields,**{k:binding[k] for k in ('professional_id','unit_id')}},deadline)
    except Exception:
        return 'V6_POLICY_UNAVAILABLE'
    if (credential.credential_ref!=policy.credential_ref or policy.clinic_write_consented is not True
            or policy.write_enrollment_authorized is not True or policy.paused is not False or policy.revoked is not False):
        return 'V6_CREDENTIAL_POLICY_MISMATCH'
    if policy.create_authorized is not True:
        return 'V6_ACCESS_READY_CREATE_STILL_CLOSED'
    return 'V6_ACCESS_AND_POLICY_PRESENT_NOT_E2E'


def main(env=None):
    env=os.environ if env is None else env
    if env.get('NEXUS_V6_PRIVATE_PREFLIGHT_APPROVED')!='YES':
        return 'V6_PREFLIGHT_DISABLED'
    try:
        binding,(key,index)=configuration(env)
        from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write,validate_v6_write_dsn
        from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
        from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
        from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
        dsn=env['NEXUS_V6_PRIVATE_DATABASE_URL'];validate_v6_write_dsn(dsn)
        # V6 connector verifies runtime identity, memberships and schema ACLs
        # before either repository can read. No legacy custody verifier used.
        def connect():return connect_v6_write(dsn)
        clock=lambda:datetime.now(timezone.utc)
        cipher=EnvelopeCipher(_KeyProvider(key))
        kw=dict(index_key=index,clock=clock,storage_profile='v6-isolated-v1')
        vault=PostgresWriteCredentialVault(connect,cipher,**kw)
        policies=PostgresWritePolicyRepository(connect,cipher,**kw)
        return inspect(binding,vault,policies,now=clock())
    except Exception:
        return 'V6_PREFLIGHT_CONFIGURATION_UNAVAILABLE'


if __name__=='__main__':
    print(main())
