"""CAS only the config pin after its immediate approved replacement.

No new scope, expiry extension, policy action, consent or credential change.
Caller holds the pre-run private owner transaction and current decoded inputs.
"""
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row
from nexus_adaptacao.google_oauth_pg_storage import _json

FIELDS=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')


def rebind_current_configuration(cur,*,cipher,index,before):
    a,p,fields,now=before['approved'],before['policy'],before['fields'],before['now']
    store=PostgresOperatorLoginStore(lambda:None,cipher,index_key=index)
    payload=dict(fields,service_id='consulta-piloto',source_ref=a.source_ref,config_revision=a.revision,config_digest=a.config_digest,max_age_seconds=60)
    sh=store._index('operator-pilot-scope-v1',[payload[k] for k in FIELDS])
    cur.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes')
    if cur.fetchone()!=(1,):raise PermissionError('One existing scope required')
    cur.execute('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s FOR UPDATE',(sh,))
    row=cur.fetchone()
    if row is None or row[2:4]!=(True,False) or row[1]!=p.valid_until or not now<row[1]<=a.content.valid_until:raise PermissionError('Existing current unextended scope required')
    previous=store._open('operator-pilot-scope-v1',sh,row[4:])
    if previous==payload:return row[0],False
    if (type(previous) is not dict or set(previous)!=set(payload) or any(previous[k]!=payload[k] for k in FIELDS)
        or previous['source_ref']!=a.source_ref or previous['max_age_seconds']!=60
        or type(previous['config_revision']) is not int or previous['config_revision']!=a.supersedes_revision
        or a.revision!=previous['config_revision']+1):raise PermissionError('Only immediate approved configuration replacement may be rebound')
    binding={k:payload[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')}
    ch=store._index('approved-service-config-v1',list(binding.values()))
    cur.execute('SELECT source_ref,NULL::timestamptz,NULL::text,revision,config_digest,valid_from,valid_until,approved_at,supersedes_revision,key_id,nonce,ciphertext FROM nexus_approved_service_config_v1.revisions WHERE binding_hash=%s AND revision=%s',(ch,previous['config_revision']))
    old=_decode_approved_row(store,cur.fetchone(),binding,now,revision=previous['config_revision'],digest=previous['config_digest'])
    if any(getattr(old.content,k)!=getattr(a.content,k) for k in ('service_id','professional_id','unit_id','duration_minutes','buffer_before_seconds','buffer_after_seconds','time_zone')):raise PermissionError('Existing service semantics must remain unchanged')
    if old.content.scheduling_rules is None or a.content.scheduling_rules is None:raise PermissionError('Approved explicit scheduling history required')
    if any(getattr(old.content.scheduling_rules,k)!=getattr(a.content.scheduling_rules,k) for k in ('specialty','required_resources','minimum_notice_minutes','first_visit_allowed','requires_human_approval','practitioner_specialties','practitioner_permitted_service_ids','practitioner_active')):raise PermissionError('Existing eligibility and approval semantics must remain unchanged')
    envelope=cipher.seal('operator-pilot-scope-v1',sh,_json(payload))
    cur.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND revision=%s AND valid_until=%s AND enabled AND NOT revoked RETURNING revision,valid_until',(*envelope,sh,row[0],row[1]))
    updated=cur.fetchone()
    if updated is None or updated[0]<=row[0] or updated[1]!=row[1]:raise PermissionError('Scope configuration CAS failed')
    return updated[0],True
