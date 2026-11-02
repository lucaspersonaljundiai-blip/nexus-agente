"""New CLOSE-only reader: historical integrity != current refresh authority.

Uses unchanged runtime62 AEAD/identity/custody decoders. Does not invoke refresh
approval.check/check_time, renewers, mutable adapters or a forged clock. Only the
new CLOSE authority is evaluated against current DB time in concrete_custody.
"""
from types import SimpleNamespace
from quarantine_plan import require

def historical_profile(a):
    from policy_profile import PrivatePolicyProfile
    profile=PrivatePolicyProfile(a[0],a[15],a[4],a[7],a[21],a[11],a[12],a[13])
    profile.validate()
    return profile

def read_snapshot(w,cur,owner):
    import common
    import renew_read_once
    import provision_read_policy as spec
    from policy_profile import PrivatePolicyProfile
    from policy_adapter import Policy,Credential,COLUMNS,validate_scope_payload
    from read_decoder import decode
    from nexus_adaptacao.google_oauth_pg_storage import _digest,_unique_object
    from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row
    import json
    cur.execute('SELECT reference,policy_binding_hash,read_binding_hash,write_binding_hash,valid_from,approved_until,'
        'run_opens_at,run_closes_at,read_authorized,write_authorized,revoked,source_ref,config_revision,config_digest,approved_by,code_hash,deployment_ref,minimum_policy_revision,scope_revision,policy_ref,consent_ref,authority_valid_until '
        'FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',
        (w.read_hash,w.run_id,w.custodian_nonce))
    a=cur.fetchone();require(a is not None and len(a)==22)
    require(bytes(a[1])==w.policy_hash and bytes(a[2])==w.read_hash and bytes(a[3])==w.write_hash)
    require(a[15]==w.code_hash and a[16]==w.deployment_ref)
    profile=historical_profile(a)
    # Deliberately NO profile.check_time(now): this is not refresh admission.
    d=w.kwargs['deps'];store=w.kwargs['store'];vault=w.kwargs['vault'];payload=w.kwargs['payload'];fields=w.reader.fields
    custody=(common.custody(cur,w.kwargs['user'],changes_enabled=w.kwargs['changes_enabled']),w.reader._scope_custody(cur),renew_read_once.custody(cur,w.kwargs['user']),spec.custody(cur))
    common.principal(cur,store,fields,False)
    cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(w.write_hash,))
    wr=cur.fetchone();secret,ref,expiry=vault._decode_fields(common.binding_fields(fields),wr)
    require(secret.get('oauth_client_id')==w.kwargs['client_id'])
    write=Credential(tuple(fields[k] for k in common.KEYS)+(w.kwargs['client_id'],tuple(secret['granted_scopes']),ref.hex(),bytes(wr[1]).hex(),secret['enrollment_reference']),expiry,True)
    del secret
    columns=COLUMNS+(('cancel_authorized','reschedule_authorized') if w.kwargs['changes_enabled'] else ())
    cur.execute('SELECT '+','.join(columns)+' FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(w.policy_hash,))
    row=cur.fetchone();require(row is not None and len(row)==len(columns));policy=Policy(w.policy_hash,*row)
    semantic=common.policy(cur,d,fields,ref,False)
    require(policy.valid_until==profile.authority_until and policy.revision>=a[17])
    require(semantic.policy_ref==a[19] and semantic.consent_ref==a[20] and policy.create_authorized is False)
    scope_fields=dict(fields,service_id='consulta-piloto');order=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')
    sh=store._index('operator-pilot-scope-v1',[scope_fields[k] for k in order])
    cur.execute('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s',(sh,))
    sr=cur.fetchone();require(sr is not None and len(sr)==7 and sr[0]==a[18] and sr[1]==profile.authority_until)
    validate_scope_payload(store._open('operator-pilot-scope-v1',sh,sr[4:]),scope_fields,profile=profile)
    cb={k:scope_fields[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')};ch=store._index('approved-service-config-v1',list(cb.values()))
    cur.execute('SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,r.key_id,r.nonce,r.ciphertext '
        'FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s',(ch,))
    cr=cur.fetchone();cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
    config=_decode_approved_row(store,cr,cb,now,revision=profile.config_revision,digest=profile.config_digest)
    require(config.source_ref==profile.source_ref and config.approver_subject==fields['google_account'] and config.approver_ref==fields['operator_id'])
    require(cr[5]<=profile.valid_from and cr[6]>=profile.authority_until)
    rh=_digest(d.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')])
    cur.execute('SELECT valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s',(rh,))
    rp=cur.fetchone();require(rp is not None and len(rp)==8 and rp[0]==profile.authority_until)
    require(json.loads(d.cipher.open('calendar-read-policy',rh,rp[5:]),object_pairs_hook=_unique_object)==payload)
    cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(w.read_hash,))
    rr=cur.fetchone();data,rexpiry=decode(d.cipher,w.read_hash,rr,payload)
    read=Credential(tuple(data[k] for k in ('clinic_id','calendar_id','google_account'))+(tuple(data['granted_scopes']),),rexpiry,True)
    envelope_ref=_digest(d.index_key,'calendar-read-envelope-reference-v1',[w.read_hash.hex(),rr[0],bytes(rr[1]).hex(),bytes(rr[2]).hex()]).hex()
    del data
    return SimpleNamespace(policy=policy,scope_row=sr,config_row=cr,custody=custody,read=read,write=write,read_envelope_ref=envelope_ref,read_policy=rp,old_profile=profile)
