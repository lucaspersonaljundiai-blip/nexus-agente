"""Single-transaction coordinator; no connection/env entrypoint, provider or logs.

The connection must be supplied by a separately verified private-owner boundary.
Never retry after COMMIT was attempted, including postcommit verification failure.
"""
from load_test_write_scope_inputs import authenticated_inputs
from write_test_scope_transaction import stage_renewal
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
import apply_real_test_runtime_acl as acl


def verify_result(cur,*,cipher,index,fields,before,receipt,retained_closed_run=None,retained_closed_count=1):
    after=authenticated_inputs(cur,cipher=cipher,index=index,fields=fields,lock=False,retained_closed_run=retained_closed_run,retained_closed_count=retained_closed_count)
    p=after['policy'];old=before['policy'];a=after['approved'];previous=before['approved']
    if (p.revision!=receipt['policy_revision'] or p.valid_until!=receipt['expires_at'] or
        any(getattr(p,k) is not True for k in ('write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')) or p.paused is not False or p.revoked is not False or
        any(getattr(p,k)!=getattr(old,k) for k in ('policy_ref','consent_ref','credential_ref')) or
        after['credential_ref']!=before['credential_ref'] or
        (a.source_ref,a.revision,a.config_digest)!=(previous.source_ref,previous.revision,previous.config_digest)):
        raise PermissionError('Renewal postimage mismatch')
    store=PostgresOperatorLoginStore(lambda:None,cipher,index_key=index)
    payload=dict(after['fields'],service_id='consulta-piloto',source_ref=a.source_ref,config_revision=a.revision,config_digest=a.config_digest,max_age_seconds=60)
    sh=store._index('operator-pilot-scope-v1',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')])
    cur.execute('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s',(sh,))
    row=cur.fetchone()
    if row is None or row[:4]!=(receipt['scope_revision'],receipt['expires_at'],True,False) or store._open('operator-pilot-scope-v1',sh,row[4:])!=payload:raise PermissionError('Scope postimage mismatch')
    cur.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes')
    if cur.fetchone()!=(1,):raise PermissionError('Unexpected scope count')


def execute_once(connection,*,cipher,index,fields,authorization_profile='two-hour-v1',reconcile_existing=False):
    attempted=False
    result=dict(status='REFUSED_BEFORE_COMMIT',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if type(reconcile_existing) is not bool or getattr(connection,'autocommit',None) is not False:raise PermissionError('Explicit transaction required')
        relations=acl.targets((acl.scope.ROOT/acl.scope.ACL_PATH).read_text())
        with connection.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10s'; SET LOCAL lock_timeout='1s'; SET LOCAL transaction_timeout='30s'; SET LOCAL search_path=pg_catalog")
            before=authenticated_inputs(cur,cipher=cipher,index=index,fields=fields,lock=True)
            baseline=acl.metadata(cur,relations)
            if reconcile_existing:
                from reconcile_test_write_scope import stage_reconciliation
                receipt=stage_reconciliation(cur,cipher=cipher,index=index,authorization_profile=authorization_profile,**before)
            else:receipt=stage_renewal(cur,cipher=cipher,index=index,authorization_profile=authorization_profile,**before)
            verify_result(cur,cipher=cipher,index=index,fields=fields,before=before,receipt=receipt)
            if acl.metadata(cur,relations)!=baseline:raise PermissionError('Runtime ACL changed')
        attempted=True
        connection.commit()
        with connection.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            verify_result(cur,cipher=cipher,index=index,fields=fields,before=before,receipt=receipt)
            if acl.metadata(cur,relations)!=baseline:raise PermissionError('Postcommit runtime ACL changed')
        connection.rollback()
        result.update(status='WRITE_SCOPE_RECONCILED_POSTCOMMIT_VERIFIED' if reconcile_existing else 'WRITE_SCOPE_RENEWED_POSTCOMMIT_VERIFIED',expires_at=receipt['expires_at'].isoformat())
    except Exception:
        result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY' if attempted else 'REFUSED_BEFORE_COMMIT'
        try:connection.rollback()
        except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    return result

