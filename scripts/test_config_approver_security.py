"""Strict private approver ACL verification and bounded first activation.

No env/network access on import. Caller supplies the authenticated owner cursor,
reviewed crypto and explicit password. Never returns password, verifier or IDs.
"""
from datetime import timedelta
import base64
import hashlib
import json
from pathlib import Path
import re
import secrets
from psycopg import sql
import inspect_next_pilot_scope_plan as scope
import inspect_integrated_pilot_acl as catalog

ROLE='nexus_pilot_config_approver_v1'
FUNCTION='nexus_service_config_admin_v1.lock_grant_for_approval(bytea)'
SEQUENCE='nexus_approved_service_config_v1.revision_seq'
SOURCE=scope.ROOT/'tools/twohour_pg_validation/activation/CURRENT_TARGET_CONFIG_APPROVER_STRUCTURE_REVIEW_ONLY.sql'
SOURCE_SHA='4d4b6e95e8ea4072d848bf1cf72bf0025c5dea00a7d084794b50927d443eb3c2'
RELATIONS={
 'nexus_operator_v1.principals':{},'nexus_operator_v1.sessions':{},
 'nexus_service_config_admin_v1.grants':{},
 'nexus_approved_service_config_v1.heads':{'INSERT':{'binding_hash','source_ref','revision','updated_at'},'UPDATE':{'revision'}},
 'nexus_approved_service_config_v1.revisions':{'INSERT':{'binding_hash','revision','source_ref','config_digest','valid_from','valid_until','approved_at','supersedes_revision','key_id','nonce','ciphertext'}}}


def strict_audit(cur,*,owner=scope.OWNER,login=False,expiry=None,head_timestamp_update=False):
    raw=SOURCE.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=SOURCE_SHA:raise PermissionError('Pinned structure source required')
    expected_body=re.search(r'CREATE FUNCTION nexus_service_config_admin_v1.lock_grant_for_approval.*?AS \$\$(.*?)\$\$;',raw.decode(),re.S).group(1)
    cur.execute('SET LOCAL search_path=pg_catalog')
    cur.execute('SELECT rolcanlogin,rolinherit,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,rolvaliduntil,rolconnlimit FROM pg_roles WHERE rolname=%s',(ROLE,))
    row=cur.fetchone()
    if row is None or row[0] is not login or row[1:7]!=(False,)*6:
        raise PermissionError('Approver role flags changed')
    if expiry is None:
        if row[7] is not None or row[8]!=-1:raise PermissionError('Unexpected existing activation')
    elif row[7]!=expiry or row[8]!=4:raise PermissionError('Finite activation changed')
    cur.execute("SELECT count(*) FROM pg_auth_members m WHERE m.member=%s::regrole OR (m.roleid=%s::regrole AND (m.member<>%s::regrole OR NOT m.admin_option))",(ROLE,ROLE,owner))
    if cur.fetchone()!=(0,):raise PermissionError('Unexpected role membership')
    for schema in ('nexus_operator_v1','nexus_service_config_admin_v1','nexus_approved_service_config_v1'):
        cur.execute('SELECT nspowner=%s::regrole,has_schema_privilege(%s,oid,\'USAGE\'),has_schema_privilege(%s,oid,\'CREATE\'),has_schema_privilege(%s,oid,\'USAGE WITH GRANT OPTION\') FROM pg_namespace WHERE nspname=%s',(owner,ROLE,ROLE,ROLE,schema))
        if cur.fetchone()!=(True,True,False,False):raise PermissionError('Schema custody or grant changed')
    cur.execute("SELECT EXISTS(SELECT 1 FROM pg_namespace n CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl,acldefault('n',n.nspowner))) a WHERE n.nspname='nexus_service_config_admin_v1' AND (a.grantee NOT IN (%s::regrole,%s::regrole) OR a.grantee=%s::regrole AND (a.privilege_type<>'USAGE' OR a.is_grantable)))",(owner,ROLE,ROLE))
    if cur.fetchone()!=(False,):raise PermissionError('Public or extra authority schema grant')
    for relation,allowed in RELATIONS.items():
        if head_timestamp_update and relation=='nexus_approved_service_config_v1.heads':
            allowed=dict(allowed,UPDATE={'revision','updated_at'})
        schema,table=relation.split('.')
        # The historical runtime auditor embeds its runtime role in the table
        # and column predicates. Bind that fixed literal to this reviewed role
        # as well as the five parameterized role positions.
        query=catalog.table_query().replace("'nexus_pilot_runtime_v1'", "'"+ROLE+"'")
        cur.execute(query,(ROLE,)*5+(schema,table));data=cur.fetchone()[0]
        if (not data['owner_is_private_principal'] or data['owner_is_runtime'] or data['runtime_member_of_owner'] or data['grant_option'] or
            data['table']!={priv:(priv=='SELECT') for priv in catalog.OPS}):
            raise PermissionError('Approver table grant mismatch')
        for name,privileges in data['columns'].items():
            if privileges!={priv:(priv=='SELECT' or name in allowed.get(priv,set())) for priv in catalog.COL_OPS}:
                raise PermissionError('Approver column grant mismatch')
        cur.execute("SELECT has_table_privilege(%s,%s,'MAINTAIN')",(ROLE,relation))
        if cur.fetchone()!=(False,):raise PermissionError('Unexpected MAINTAIN')
    cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema' AND (n.nspname||'.'||c.relname)<>ALL(%s) AND CASE WHEN c.relkind IN ('r','p','v','m','f') THEN (has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN') OR has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')) ELSE false END",(list(RELATIONS),ROLE,ROLE))
    if cur.fetchone()!=(0,):raise PermissionError('Approver access outside reviewed tables')
    cur.execute("SELECT has_sequence_privilege(%s,%s,'USAGE'),has_sequence_privilege(%s,%s,'SELECT,UPDATE,USAGE WITH GRANT OPTION')",(ROLE,SEQUENCE,ROLE,SEQUENCE))
    if cur.fetchone()!=(True,False):raise PermissionError('Revision sequence grant changed')
    cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname !~ '^pg_' AND (n.nspname||'.'||c.relname)<>%s AND CASE WHEN c.relkind='S' THEN has_sequence_privilege(%s,c.oid,'USAGE,SELECT,UPDATE') ELSE false END",(SEQUENCE,ROLE))
    if cur.fetchone()!=(0,):raise PermissionError('Unexpected sequence access')
    cur.execute('SELECT proowner=%s::regrole,prosecdef,provolatile,proconfig,prosrc FROM pg_proc WHERE oid=%s::regprocedure',(owner,FUNCTION))
    row=cur.fetchone()
    if row is None or row[:4]!=(True,True,'v',['search_path=pg_catalog']) or row[4].strip()!=expected_body.strip():
        raise PermissionError('Grant lock function changed')
    cur.execute("SELECT r.rolname,a.privilege_type,a.is_grantable FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a LEFT JOIN pg_roles r ON r.oid=a.grantee WHERE p.oid=%s::regprocedure",(FUNCTION,))
    entries=cur.fetchall()
    if set(entries)!={(owner,'EXECUTE',False),(ROLE,'EXECUTE',False)}:
        raise PermissionError('Public or extra function EXECUTE')
    cur.execute("SELECT has_function_privilege('nexus_pilot_runtime_v1',%s,'EXECUTE'),has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",(FUNCTION,ROLE,FUNCTION))
    if cur.fetchone()!=(False,False):raise PermissionError('Runtime or grant-option function access')
    return True


def scoped_grant_fields(fields):
    return dict(issuer='https://accounts.google.com',subject=fields['google_account'],
        operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],
        service_id='consulta-piloto',professional_id='profissional-piloto',unit_id='unidade-piloto')


def activate(cur,*,cipher,index,fields,password,owner=scope.OWNER):
    if type(password) is not str or not (re.fullmatch('[A-Za-z0-9_-]{64}',password) or
        (re.fullmatch('[A-Za-z0-9+/]{43}=',password) and
         base64.b64encode(base64.b64decode(password,validate=True)).decode()==password)):
        raise ValueError('Explicit generated credential required')
    cur.execute("SET LOCAL statement_timeout='10s'; SET LOCAL lock_timeout='1s'; SET LOCAL transaction_timeout='30s'")
    strict_audit(cur,owner=owner)
    cur.execute('LOCK TABLE nexus_operator_v1.principals,nexus_service_config_admin_v1.grants IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    store=scope.PostgresOperatorLoginStore(scope.forbidden_connect,cipher,index_key=index)
    sh=store._index('subject',['https://accounts.google.com',fields['google_account']])
    cur.execute('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s FOR SHARE',(sh,))
    row=cur.fetchone()
    expected=dict(issuer='https://accounts.google.com',subject=fields['google_account'],
        operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],google_link_authorized=True)
    if row is None or row[0] is not True or scope.decode(cipher,'operator-principal',sh,row[1:])!=expected:
        raise PermissionError('Approved operator principal changed')
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_service_config_admin_v1.grants)')
    if cur.fetchone()!=(True,):raise PermissionError('Existing authority must not be overwritten')
    cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp() AND opens_at<clock_timestamp()+interval '30 seconds')")
    if cur.fetchone()!=(True,):raise PermissionError('Current or imminent pilot')
    binding=scoped_grant_fields(fields)
    locator=store._index('service-config-administrator-v1',list(binding.values()))
    cur.execute("WITH anchor AS MATERIALIZED(SELECT clock_timestamp() AS t) SELECT t,t+interval '30 minutes' FROM anchor")
    starts,expiry=cur.fetchone()
    reference='config-owner-test-20261114-'+secrets.token_hex(12)
    payload=dict(binding,grant_ref=reference,permission='approve_service_config')
    envelope=cipher.seal('service-config-administrator-v1',locator,scope._json(payload))
    cur.execute('INSERT INTO nexus_service_config_admin_v1.grants(binding_hash,revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext) VALUES (%s,1,%s,%s,true,false,false,%s,%s,%s) RETURNING revision',(locator,starts,expiry,*envelope))
    revision=cur.fetchone()[0]
    # libpq creates a SCRAM verifier: never place the clear password in SQL.
    verifier=cur.connection.pgconn.encrypt_password(password.encode(),ROLE.encode(),b'scram-sha-256').decode()
    if not verifier.startswith('SCRAM-SHA-256$'):raise PermissionError('SCRAM verifier required')
    cur.execute(sql.SQL('ALTER ROLE {} LOGIN CONNECTION LIMIT 4 PASSWORD {} VALID UNTIL {}').format(
        sql.Identifier(ROLE),sql.Literal(verifier),sql.Literal(expiry.isoformat())))
    strict_audit(cur,owner=owner,login=True,expiry=expiry)
    return dict(locator=locator,revision=revision,starts=starts,expiry=expiry,payload=payload)


def verify_grant(cur,*,cipher,record,owner=scope.OWNER,head_timestamp_update=False):
    strict_audit(cur,owner=owner,login=True,expiry=record['expiry'],head_timestamp_update=head_timestamp_update)
    cur.execute('SELECT revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext FROM nexus_service_config_admin_v1.grants WHERE binding_hash=%s',(record['locator'],))
    row=cur.fetchone()
    if row is None or row[:6]!=(record['revision'],record['starts'],record['expiry'],True,False,False):
        raise PermissionError('Scoped authority changed')
    if scope.decode(cipher,'service-config-administrator-v1',record['locator'],row[6:])!=record['payload']:
        raise PermissionError('Scoped authority envelope changed')
    cur.execute('SELECT count(*)=1 AND max(valid_until)>clock_timestamp() FROM nexus_service_config_admin_v1.grants')
    if cur.fetchone()!=(True,):raise PermissionError('Authority expiry or count changed')

