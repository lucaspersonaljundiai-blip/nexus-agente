"""Renew an expired, unchanged TEST approver using an authenticated session.

No connection, environment read, provider request or commit on import. The
private entrypoint owns the single commit. This never sets a role password,
creates a grant, enables a revoked grant, changes WRITE policy or starts a pilot.
"""
from datetime import timedelta
from psycopg import sql
import test_config_approver_security as security
from nexus_adaptacao.google_operator_login_pg import _session

scope=security.scope


def renew(cur,*,cipher,index,fields,owner=scope.OWNER):
    cur.execute("SET LOCAL statement_timeout='10s'; SET LOCAL lock_timeout='1s'; SET LOCAL transaction_timeout='30s'")
    cur.execute('LOCK TABLE nexus_operator_v1.principals,nexus_operator_v1.sessions,nexus_service_config_admin_v1.grants,nexus_approved_service_config_v1.heads,public.nexus_family_pilot_window IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    store=scope.PostgresOperatorLoginStore(scope.forbidden_connect,cipher,index_key=index)
    subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
    cur.execute('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s FOR SHARE',(subject,))
    row=cur.fetchone()
    expected=dict(issuer='https://accounts.google.com',subject=fields['google_account'],operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],google_link_authorized=True)
    if row is None or row[0] is not True or scope.decode(cipher,'operator-principal',subject,row[1:])!=expected:
        raise PermissionError('Approved principal changed')
    binding=security.scoped_grant_fields(fields)
    locator=store._index('service-config-administrator-v1',list(binding.values()))
    cur.execute('SELECT revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext FROM nexus_service_config_admin_v1.grants WHERE binding_hash=%s FOR UPDATE',(locator,))
    grant=cur.fetchone()
    cur.execute('SELECT clock_timestamp()')
    now=cur.fetchone()[0]
    if grant is None or grant[3:6]!=(True,False,False) or not grant[1]<grant[2]<=now:
        raise PermissionError('Only expired enabled authority may be renewed')
    payload=scope.decode(cipher,'service-config-administrator-v1',locator,grant[6:])
    if (type(payload) is not dict or set(payload)!=set(binding)|{'grant_ref','permission'} or
        any(payload[k]!=v for k,v in binding.items()) or payload['permission']!='approve_service_config' or
        type(payload['grant_ref']) is not str or not payload['grant_ref']):
        raise PermissionError('Authority binding changed')
    cur.execute('SELECT count(*) FROM nexus_service_config_admin_v1.grants')
    if cur.fetchone()!=(1,):raise PermissionError('Unexpected authority count')
    cur.execute("SELECT has_column_privilege(%s,'nexus_approved_service_config_v1.heads','updated_at','UPDATE')",(security.ROLE,))
    timestamp_allowed=cur.fetchone()[0]
    security.strict_audit(cur,owner=owner,login=True,expiry=grant[2],head_timestamp_update=timestamp_allowed)
    cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp() AND opens_at<clock_timestamp()+interval '30 seconds')")
    if cur.fetchone()!=(True,):raise PermissionError('Current or imminent pilot')
    cur.execute("SELECT to_regclass('nexus_pilot_refresh_v1.private_approvals') IS NOT NULL")
    if cur.fetchone()==(True,):
        cur.execute('LOCK TABLE nexus_pilot_refresh_v1.private_approvals IN SHARE ROW EXCLUSIVE MODE NOWAIT')
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals)')
        if cur.fetchone()!=(True,):raise PermissionError('Existing private pilot approval')
    config_locator=store._index('approved-service-config-v1',[binding[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')])
    cur.execute('SELECT revision,revoked_at,revocation_ref FROM nexus_approved_service_config_v1.heads WHERE binding_hash=%s FOR SHARE',(config_locator,))
    head=cur.fetchone()
    if head is not None and head[1:]!=(None,None):raise PermissionError('Configuration revoked')
    cur.execute('SELECT session_hash,expires_at,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions WHERE subject_hash=%s AND NOT revoked AND expires_at>%s FOR SHARE',(subject,now))
    sessions=cur.fetchall()
    if len(sessions)!=1:raise PermissionError('One current authenticated session required')
    digest,expires,*envelope=sessions[0]
    session=_session(scope.decode(cipher,'operator-session',bytes(digest),envelope))
    context=session.context
    if (session.revoked or not session.google_link_authorized or
        context.expires_at!=expires or not session.authenticated_at<=now<expires or
        (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)!=
        (fields['operator_id'],fields['clinic_id'],fields['calendar_id'],fields['google_account'])):
        raise PermissionError('Authenticated session binding changed')
    expiry=min(now+timedelta(hours=24),expires)
    if expiry<=now+timedelta(minutes=5):raise PermissionError('Session margin too short')
    # Serialize revisions and preserve every existing ciphertext/permission flag.
    cur.execute('UPDATE nexus_service_config_admin_v1.grants SET valid_from=%s,valid_until=%s WHERE binding_hash=%s AND revision=%s AND valid_until=%s AND permission_enabled AND NOT paused AND NOT revoked RETURNING revision',(now,expiry,locator,grant[0],grant[2]))
    changed=cur.fetchone()
    if changed is None or changed[0]<=grant[0]:raise PermissionError('Revision fence failed')
    cur.execute(sql.SQL('ALTER ROLE {} VALID UNTIL {}').format(sql.Identifier(security.ROLE),sql.Literal(expiry.isoformat())))
    if not timestamp_allowed:
        cur.execute(sql.SQL('GRANT UPDATE(updated_at) ON nexus_approved_service_config_v1.heads TO {}').format(sql.Identifier(security.ROLE)))
    record=dict(locator=locator,revision=changed[0],starts=now,expiry=expiry,payload=payload,current_configuration_revision=None if head is None else head[0])
    security.verify_grant(cur,cipher=cipher,record=record,owner=owner,head_timestamp_update=True)
    return record
