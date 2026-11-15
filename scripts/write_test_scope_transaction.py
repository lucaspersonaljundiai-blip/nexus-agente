"""Internal atomic SQL stage. Never connects, commits, prints or calls a provider.

Caller must use a private owner transaction, fresh authenticated inputs and
plan_renewal. This helper alone is not a connected activation entrypoint.
"""
from plan_test_write_scope_renewal import plan_renewal
from nexus_adaptacao.google_oauth_pg_storage import _digest, _json
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore


def stage_renewal(cur, *, cipher, index, fields, policy, approved, credential_ref, now, session_expires_at,
        authorization_profile='two-hour-v1'):
    plan=plan_renewal(fields=fields,policy=policy,approved=approved,credential_ref=credential_ref,now=now,session_expires_at=session_expires_at,
        authorization_profile=authorization_profile)
    store=PostgresOperatorLoginStore(lambda: (_ for _ in ()).throw(PermissionError()),cipher,index_key=index)
    ph=_digest(index,'google-write-policy-binding-v1',[fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')])
    binding=dict(clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],service_id='consulta-piloto',professional_id=fields['professional_id'],unit_id=fields['unit_id'])
    ch=store._index('approved-service-config-v1',list(binding.values()))
    payload=plan['scope_payload']
    sh=store._index('operator-pilot-scope-v1',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')])
    cur.execute('SHOW transaction_isolation')
    if cur.fetchone()!=('read committed',):raise PermissionError('READ COMMITTED required')
    # Fixed order, no implicit wait and no concurrent policy/config/scope writer.
    cur.execute('LOCK TABLE nexus_google_write_policy_v1.policies,nexus_approved_service_config_v1.heads,nexus_operator_pilot_scope_v1.scopes IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    cur.execute('SELECT source_ref,revision,revoked_at,revocation_ref FROM nexus_approved_service_config_v1.heads WHERE binding_hash=%s',(ch,))
    if cur.fetchone()!=(approved.source_ref,approved.revision,None,None):raise PermissionError('Configuration head changed')
    cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(ph,))
    row=cur.fetchone()
    if (row is None or row[:10]!=(policy.revision,policy.valid_until,True,True,False,False,False,False,False,False) or
        store._open('google-write-policy-v1',ph,row[10:])!=plan['preserved_policy_payload']):raise PermissionError('Policy snapshot changed')
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_operator_pilot_scope_v1.scopes)')
    if cur.fetchone()!=(True,):raise PermissionError('Existing scope requires reconciliation')
    cur.execute('SELECT clock_timestamp()')
    observed=cur.fetchone()[0]
    if observed<now or (plan['expires_at']-observed).total_seconds()<900:raise PermissionError('Coverage elapsed')
    cur.execute('UPDATE nexus_google_write_policy_v1.policies SET valid_until=%s,create_authorized=true,refresh_authorized=true,cancel_authorized=true,reschedule_authorized=true WHERE binding_hash=%s AND revision=%s RETURNING revision',
        (plan['expires_at'],ph,policy.revision))
    changed=cur.fetchone()
    if changed is None or type(changed[0]) is not int or changed[0]<=policy.revision:raise PermissionError('Policy CAS or revision trigger failed')
    envelope=cipher.seal('operator-pilot-scope-v1',sh,_json(payload))
    cur.execute('INSERT INTO nexus_operator_pilot_scope_v1.scopes(binding_hash,revision,valid_until,enabled,revoked,key_id,nonce,ciphertext) VALUES(%s,1,%s,true,false,%s,%s,%s) RETURNING revision',
        (sh,plan['expires_at'],*envelope))
    inserted=cur.fetchone()
    if inserted is None or type(inserted[0]) is not int or inserted[0]<1:raise PermissionError('Scope revision missing')
    return dict(policy_revision=changed[0],scope_revision=inserted[0],expires_at=plan['expires_at'])

