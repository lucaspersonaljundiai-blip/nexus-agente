"""CAS renewal of existing expired TEST authority; no commit or provider.

Preserves enabled action flags and immutable consent/credential provenance.
Never creates a scope or reenables paused, disabled or revoked authority.
"""
from dataclasses import replace
from plan_test_write_scope_renewal import plan_renewal
from nexus_adaptacao.google_oauth_pg_storage import _digest,_json
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row

FLAGS=('create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')
FIELDS=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')


def stage_reconciliation(cur,*,cipher,index,fields,policy,approved,credential_ref,now,session_expires_at,
        authorization_profile='twenty-four-hour-v1'):
    if any(getattr(policy,k) is not True for k in FLAGS):
        raise PermissionError('Existing enabled actions required')
    # Reuse the pure identity/provenance/expiry bounds without changing flags.
    plan=plan_renewal(fields=fields,policy=replace(policy,**dict.fromkeys(FLAGS,False)),approved=approved,
        credential_ref=credential_ref,now=now,session_expires_at=session_expires_at,authorization_profile=authorization_profile)
    store=PostgresOperatorLoginStore(lambda:(_ for _ in ()).throw(PermissionError()),cipher,index_key=index)
    payload=plan['scope_payload']
    ph=_digest(index,'google-write-policy-binding-v1',[fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')])
    binding={k:payload[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')}
    ch=store._index('approved-service-config-v1',list(binding.values()))
    sh=store._index('operator-pilot-scope-v1',[payload[k] for k in FIELDS])
    cur.execute('SHOW transaction_isolation')
    if cur.fetchone()!=('read committed',):raise PermissionError('READ COMMITTED required')
    cur.execute('LOCK TABLE nexus_google_write_policy_v1.policies,nexus_approved_service_config_v1.heads,nexus_approved_service_config_v1.revisions,nexus_operator_pilot_scope_v1.scopes IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    cur.execute('SELECT source_ref,revision,revoked_at,revocation_ref FROM nexus_approved_service_config_v1.heads WHERE binding_hash=%s',(ch,))
    if cur.fetchone()!=(approved.source_ref,approved.revision,None,None):raise PermissionError('Configuration changed')
    cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(ph,))
    row=cur.fetchone()
    if (row is None or row[:10]!=(policy.revision,policy.valid_until,True,True,True,True,True,True,False,False) or
        store._open('google-write-policy-v1',ph,row[10:])!=plan['preserved_policy_payload']):
        raise PermissionError('Policy preimage changed')
    cur.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes')
    if cur.fetchone()!=(1,):raise PermissionError('One existing scope required')
    cur.execute('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s FOR UPDATE',(sh,))
    old=cur.fetchone()
    if old is None or type(old[0]) is not int or old[0]<1 or old[2:4]!=(True,False) or not old[1]<=now:
        raise PermissionError('Only existing expired enabled scope may be reconciled')
    previous=store._open('operator-pilot-scope-v1',sh,old[4:])
    if (type(previous) is not dict or set(previous)!=set(payload) or any(previous[k]!=payload[k] for k in FIELDS) or
        previous['source_ref']!=approved.source_ref or type(previous['config_revision']) is not int or
        not 1<=previous['config_revision']<=approved.revision or previous['max_age_seconds']!=60):
        raise PermissionError('Scope provenance changed')
    cur.execute('SELECT source_ref,NULL::timestamptz,NULL::text,revision,config_digest,valid_from,valid_until,approved_at,supersedes_revision,key_id,nonce,ciphertext FROM nexus_approved_service_config_v1.revisions WHERE binding_hash=%s AND revision=%s',(ch,previous['config_revision']))
    _decode_approved_row(store,cur.fetchone(),binding,now,revision=previous['config_revision'],digest=previous['config_digest'])
    cur.execute('SELECT clock_timestamp()');observed=cur.fetchone()[0]
    if observed<now or (plan['expires_at']-observed).total_seconds()<900:raise PermissionError('Coverage elapsed')
    cur.execute('UPDATE nexus_google_write_policy_v1.policies SET valid_until=%s WHERE binding_hash=%s AND revision=%s AND valid_until=%s RETURNING revision',(plan['expires_at'],ph,policy.revision,policy.valid_until))
    changed=cur.fetchone()
    if changed is None or changed[0]<=policy.revision:raise PermissionError('Policy revision fence failed')
    envelope=cipher.seal('operator-pilot-scope-v1',sh,_json(payload))
    cur.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET valid_until=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND revision=%s AND valid_until=%s AND enabled AND NOT revoked RETURNING revision',(plan['expires_at'],*envelope,sh,old[0],old[1]))
    updated=cur.fetchone()
    if updated is None or updated[0]<=old[0]:raise PermissionError('Scope revision fence failed')
    return dict(policy_revision=changed[0],scope_revision=updated[0],expires_at=plan['expires_at'])
