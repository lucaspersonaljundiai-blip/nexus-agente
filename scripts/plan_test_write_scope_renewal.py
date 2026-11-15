"""Pure bounded renewal plan. No SQL, network, secret loading or approval issuance.

Inputs must be authenticated and freshly reread by a separate owner transaction.
A successful plan is not permission to execute or start the pilot.
"""
from datetime import datetime, timedelta
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nexus_integrado'))
from nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy
from nexus_adaptacao.google_approved_service_config_pg import ApprovedServiceConfig

FIELDS=('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')
SCOPE_FIELDS=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')


def plan_renewal(*, fields, policy, approved, credential_ref, now, session_expires_at,
        authorization_profile='two-hour-v1'):
    if authorization_profile not in ('two-hour-v1','twenty-four-hour-v1'):
        raise ValueError('Explicit bounded authorization profile required')
    if type(fields) is not dict or set(fields)!=set(FIELDS):raise ValueError('Exact binding required')
    if any(type(v) is not str or not v or len(v)>512 for v in fields.values()):raise ValueError('Invalid binding')
    if type(policy) is not CurrentWritePolicy or type(approved) is not ApprovedServiceConfig:raise ValueError('Verified records required')
    if any(getattr(policy,k)!=fields[k] for k in FIELDS):raise ValueError('Foreign policy')
    if (fields['professional_id'],fields['unit_id'])!=('profissional-piloto','unidade-piloto'):raise ValueError('Test scope required')
    c=approved.content
    if (approved.clinic_id,approved.calendar_id,c.service_id,c.professional_id,c.unit_id)!=(fields['clinic_id'],fields['calendar_id'],'consulta-piloto',fields['professional_id'],fields['unit_id']):raise ValueError('Foreign configuration')
    for instant in (now,session_expires_at,policy.valid_until,c.effective_from,c.valid_until,approved.approved_at):
        if type(instant) is not datetime or instant.tzinfo is None or instant.utcoffset() is None:raise ValueError('Aware time required')
    if not approved.approved_at<=now or not c.effective_from<=now<c.valid_until:raise ValueError('Configuration not current')
    if (policy.write_enrollment_authorized is not True or policy.clinic_write_consented is not True or
        policy.paused is not False or policy.revoked is not False or
        any(getattr(policy,k) is not False for k in ('create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized'))):raise ValueError('Unexpected policy state')
    if policy.valid_until>now:raise ValueError('Only expired inactive policy may be renewed')
    if type(credential_ref) is not bytes or len(credential_ref)!=32 or policy.credential_ref!=credential_ref.hex():raise ValueError('Credential mismatch')
    if (type(policy.revision) is not int or not 0<policy.revision<9223372036854775807 or
        type(approved.revision) is not int or not 0<approved.revision<9223372036854775807 or
        type(approved.config_digest) is not str or not re.fullmatch('[0-9a-f]{64}',approved.config_digest)):
        raise ValueError('Invalid revision or digest')
    for ref in (policy.policy_ref,policy.consent_ref,approved.source_ref):
        if type(ref) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',ref):raise ValueError('Invalid provenance')
    duration=86400 if authorization_profile=='twenty-four-hour-v1' else 7200
    expiry=min(now+timedelta(seconds=duration),session_expires_at,c.valid_until)
    if expiry-now<timedelta(minutes=15):raise ValueError('Insufficient coverage')
    payload={k:fields[k] for k in SCOPE_FIELDS if k!='service_id'}
    payload['service_id']='consulta-piloto'
    payload.update(source_ref=approved.source_ref,config_revision=approved.revision,config_digest=approved.config_digest,max_age_seconds=60)
    return dict(expected_policy_revision=policy.revision,expires_at=expiry,scope_payload=payload,
        preserved_policy_payload=dict(fields,policy_ref=policy.policy_ref,consent_ref=policy.consent_ref,credential_ref=policy.credential_ref),
        action_flags=dict(create_authorized=True,refresh_authorized=True,cancel_authorized=True,reschedule_authorized=True))

