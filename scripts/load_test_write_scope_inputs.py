"""Fresh authenticated inputs on caller's single private owner transaction.

No connection, mutation, COMMIT, credential refresh, provider call or secret output.
Use lock=True immediately before stage_renewal; lock=False only for inspection.
"""
from datetime import timedelta
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore, _session
from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row
from nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_pg_storage import _digest


def authenticated_inputs(cur,*,cipher,index,fields,lock=False,retained_closed_run=None,retained_closed_count=1):
    if type(lock) is not bool:raise ValueError()
    cur.execute('SHOW transaction_isolation')
    if cur.fetchone()!=('read committed',):raise PermissionError('READ COMMITTED required')
    if lock:
        cur.execute('LOCK TABLE nexus_operator_v1.principals,nexus_operator_v1.sessions,nexus_google_write_oauth_v1.credentials,nexus_google_write_oauth_v1.credential_locks,nexus_google_write_policy_v1.policies,nexus_approved_service_config_v1.heads,nexus_approved_service_config_v1.revisions,nexus_operator_pilot_scope_v1.scopes,public.nexus_family_pilot_window,nexus_pilot_refresh_v1.private_approvals IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
    if retained_closed_run is None:
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp() AND opens_at<clock_timestamp()+interval '30 seconds') AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals)")
    else:
        import re
        from nexus_adaptacao.google_oauth_pg_storage import _binding
        from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
        if type(retained_closed_count) is not int or not 1<=retained_closed_count<=3:raise PermissionError('Exact bounded closed chain required')
        if type(retained_closed_run) is not str or not re.fullmatch('[A-Za-z0-9_-]{16,128}',retained_closed_run):raise PermissionError('Exact retained closed run required')
        group=_binding(VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),index)
        cur.execute("""SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp() AND opens_at<clock_timestamp()+interval '30 seconds')
            AND (SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals)=%s
            AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations)
            AND EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals a
                JOIN nexus_pilot_refresh_v1.fences f ON (f.group_id,f.run_id)=(a.group_id,a.run_id)
                JOIN public.nexus_family_pilot_window w ON (w.clinic_id,w.active_run_id)=(f.clinic_id,f.run_id)
                WHERE a.group_id=%s AND a.run_id=%s AND f.clinic_id=%s
                AND f.state='CLOSED' AND f.generation=%s AND f.owner_nonce IS NOT NULL
                AND f.maintenance_until<=clock_timestamp() AND f.authority_until=a.run_closes_at
                AND f.refresh_ready_until IS NULL AND f.custodian_nonce IS NULL
                AND NOT f.read_refresh_authorized AND NOT f.write_refresh_authorized
                AND a.execution_claim_nonce IS NOT NULL AND a.execution_claimed_at IS NOT NULL
                AND a.authority_valid_until<=clock_timestamp() AND w.closes_at=a.run_closes_at)""",(retained_closed_count,group,retained_closed_run,fields['clinic_id'],2*retained_closed_count))
    if cur.fetchone()!=(True,):raise PermissionError('Concurrent pilot authority')
    def refuse():raise PermissionError('Secondary transaction forbidden')
    store=PostgresOperatorLoginStore(refuse,cipher,index_key=index)
    subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
    cur.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s',(subject,))
    row=cur.fetchone()
    expected=dict(issuer='https://accounts.google.com',subject=fields['google_account'],operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],google_link_authorized=True)
    if (row is None or row[1] is not True or bytes(row[0])!=store._index('clinic',[fields['clinic_id']]) or store._open('operator-principal',subject,row[2:])!=expected):raise PermissionError('Principal mismatch')
    cur.execute('SELECT session_hash,expires_at,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions WHERE subject_hash=%s AND revoked=false AND expires_at>clock_timestamp()+interval \'15 minutes\' ORDER BY expires_at DESC LIMIT 2',(subject,))
    sessions=cur.fetchall()
    # Ambiguous live sessions are not silently selected for administrative custody.
    if len(sessions)!=1:raise PermissionError('One current operator session required')
    row=sessions[0];record=_session(store._open('operator-session',bytes(row[0]),row[2:]));context=record.context
    if (record.revoked or record.google_link_authorized is not True or record.authenticated_at>now or context.expires_at!=row[1] or context.expires_at<=now+timedelta(minutes=15) or any(getattr(context,k)!=fields[k] for k in ('operator_id','clinic_id','calendar_id')) or context.expected_google_account!=fields['google_account']):raise PermissionError('Session mismatch')
    vault=PostgresWriteCredentialVault(refuse,cipher,index_key=index,clock=lambda:now)
    wh=vault._binding_fields(fields)
    cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(wh,))
    credential=cur.fetchone()
    if credential is None:raise PermissionError('Credential missing')
    data,reference,_=vault._decode_fields(fields,credential);del data
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s)',(wh,))
    if cur.fetchone()!=(True,):raise PermissionError('Credential enrollment locked')
    scoped=dict(fields,professional_id='profissional-piloto',unit_id='unidade-piloto')
    ph=_digest(index,'google-write-policy-binding-v1',list(scoped.values()))
    cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(ph,))
    row=cur.fetchone()
    if row is None:raise PermissionError('Policy missing')
    payload=store._open('google-write-policy-v1',ph,row[10:])
    if set(payload)!=set(scoped)|{'policy_ref','consent_ref','credential_ref'} or any(payload[k]!=v for k,v in scoped.items()) or payload['credential_ref']!=reference.hex():raise PermissionError('Policy provenance mismatch')
    names=('write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized','paused','revoked')
    if any(type(v) is not bool for v in row[2:10]):raise PermissionError('Policy flags invalid')
    policy=CurrentWritePolicy(**payload,revision=row[0],valid_until=row[1],**dict(zip(names,row[2:10])))
    binding=dict(clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],service_id='consulta-piloto',professional_id=scoped['professional_id'],unit_id=scoped['unit_id'])
    ch=store._index('approved-service-config-v1',list(binding.values()))
    cur.execute('SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s',(ch,))
    approved=_decode_approved_row(store,cur.fetchone(),binding,now)
    return dict(fields=scoped,policy=policy,approved=approved,credential_ref=bytes(reference),now=now,session_expires_at=context.expires_at)
