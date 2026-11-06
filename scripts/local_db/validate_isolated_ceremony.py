"""Exercise supervised OIDC candidate intake in a fresh local PostgreSQL cluster.

Use the checkout's venv as an ordinary Linux/WSL user. No provider connection,
live callback, principal, Calendar grant, or appointment is requested. The client,
issuer, operator subject and all secrets are generated or synthetic fixtures.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import ipaddress
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from unittest.mock import patch

import psycopg
from psycopg import sql
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


OWNER = 'nexus_ceremony_lab_owner'
RUNTIME = 'nexus_pilot_runtime_v1'
PAIRER = 'nexus_ceremony_lab_pairer'
BIN = Path('/usr/lib/postgresql/18/bin')

# This role can authorize one browser. It cannot read identities or approve administrators.
GRANTS = """
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA nexus_identification_v1 TO nexus_ceremony_lab_pairer, nexus_pilot_runtime_v1;
GRANT USAGE ON SCHEMA nexus_operator_v1 TO nexus_pilot_runtime_v1;
GRANT INSERT (supervisor_hash,active) ON nexus_identification_v1.supervisors TO nexus_ceremony_lab_pairer;
GRANT INSERT (challenge_hash,supervisor_hash,browser_hash,expires_at,key_id,nonce,ciphertext)
 ON nexus_identification_v1.challenges TO nexus_ceremony_lab_pairer;
GRANT INSERT, DELETE, SELECT ON nexus_operator_v1.browser_starts TO nexus_pilot_runtime_v1;
GRANT INSERT (browser_hash,expires_at,key_id,nonce,ciphertext)
 ON nexus_operator_v1.browser_callbacks TO nexus_pilot_runtime_v1;
GRANT SELECT (browser_hash,expires_at,key_id,nonce,ciphertext)
 ON nexus_operator_v1.browser_callbacks TO nexus_pilot_runtime_v1;
GRANT SELECT (supervisor_hash, active), UPDATE (lock_marker) ON nexus_identification_v1.supervisors
 TO nexus_pilot_runtime_v1;
GRANT SELECT (challenge_hash,supervisor_hash,browser_hash,expires_at,revoked,claimed_at,key_id,nonce,ciphertext),
 UPDATE (claimed_at) ON nexus_identification_v1.challenges TO nexus_pilot_runtime_v1;
GRANT INSERT (state_hash,challenge_hash,preauth_hash,csrf_hash,expires_at,key_id,nonce,ciphertext)
 ON nexus_identification_v1.intents TO nexus_pilot_runtime_v1;
GRANT SELECT (state_hash,challenge_hash,preauth_hash,csrf_hash,expires_at,key_id,nonce,ciphertext,claimed_at),
 UPDATE (claimed_at) ON nexus_identification_v1.intents TO nexus_pilot_runtime_v1;
"""
CANDIDATE_COLUMNS='challenge_hash,supervisor_hash,verified_at,expires_at,key_id,nonce,ciphertext'


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def private_text(path, contents):
    with path.open('x', encoding='utf-8') as f:
        f.write(contents)


def control(*args, check=True):
    return subprocess.run([str(BIN / args[0]), *map(str,args[1:])],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          check=check,timeout=45).returncode


def create_cluster(root, db, owner_password):
    data=root/'data'
    pw=root/'init-password'
    private_text(pw, owner_password+'\n')
    try:
        control('initdb','-D',data,'--username='+OWNER,'--pwfile='+str(pw),
                '--auth-local=scram-sha-256','--auth-host=scram-sha-256','--no-locale','-E','UTF8')
    finally:
        pw.unlink()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    require(port>1023,'port')
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    now=datetime.now(timezone.utc)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    certificate=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(minutes=2)).not_valid_after(now+timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                        x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False)
        .sign(key,hashes.SHA256()))
    (data/'server.key').write_bytes(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    (data/'server.crt').write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (data/'pg_hba.conf').write_text(
        f'local postgres,{db} {OWNER} scram-sha-256\n'
        f'hostssl {db} {RUNTIME},{PAIRER} 127.0.0.1/32 scram-sha-256\n'
        'local all all reject\nhost all all 0.0.0.0/0 reject\nhost all all ::/0 reject\n')
    with (data/'postgresql.conf').open('a') as f:
        f.write(f"\nlisten_addresses='127.0.0.1'\nport={port}\nunix_socket_directories='{root}'\nssl=on\n"
                "password_encryption='scram-sha-256'\nlog_statement='none'\nlog_min_error_statement='panic'\n")
    control('pg_ctl','-D',data,'-l',root/'server.log','-w','start')
    return port


def dispatch(app, path, cookies, *, csrf=None, query=''):
    env=dict(PATH_INFO=path, REQUEST_METHOD='POST' if csrf else 'GET',
             HTTP_HOST='localhost', QUERY_STRING=query, CONTENT_LENGTH='0',
             HTTP_COOKIE='; '.join(f'{k}={v}' for k,v in cookies.items()))
    env['wsgi.url_scheme']='https'
    if csrf:
        env.update(HTTP_X_CSRF_TOKEN=csrf,HTTP_ORIGIN='https://localhost')
    result={}
    def respond(status,headers):
        result['status']=int(status.split()[0])
        for name,value in headers:
            if name.lower()=='set-cookie':
                key,word=value.split(';')[0].split('=',1)
                cookies[key]=word
    return result,b''.join(app(env,respond))


class FixtureIssuer:
    """Uses the repo's RS256 signing fixture; no token-exchange request leaves the process."""
    def __init__(self, client_id):
        from test_google_oauth_identity import SignedFixtureTests
        from test_google_operator_login import GoogleLoginTests
        SignedFixtureTests.setUpClass()
        self.signed=GoogleLoginTests.signed
        self.signer=SimpleNamespace(key=SignedFixtureTests.key,b64=GoogleLoginTests.b64,
                claim_changes={'aud':client_id},claim_remove=(),header_changes={})
        self.public=SignedFixtureTests.public
        self.client=client_id
        self.pending={}
        self.exchange_count=0

    def certs(self, now):
        return {'fixture-key':self.public},now+timedelta(minutes=10)

    def factory(self,config,*,scopes,state,code_verifier):
        params,code,outcome=self.pending.pop(state)
        require(config['web']['client_id']==self.client and scopes==['openid'],'exchange_client')
        pkce=base64.urlsafe_b64encode(sha256(code_verifier.encode()).digest()).rstrip(b'=').decode()
        require(params['code_challenge_method']==['S256'] and params['code_challenge']==[pkce],'pkce')
        fixture=self
        class Exchange:
            def fetch_token(self,**kwargs):
                require(kwargs==dict(code=code,code_verifier=code_verifier),'exchange_params')
                fixture.exchange_count+=1
                nonce=params['nonce'][0] if outcome!='bad_nonce' else secrets.token_urlsafe(32)
                fixture.signer.now=datetime.now(timezone.utc)
                token=fixture.signed(fixture.signer,nonce)
                if outcome=='bad_signature':
                    head,signature=token.rsplit('.',1)
                    # Modify the high bits of a signature byte while keeping valid base64url.
                    token=head+'.'+('A' if signature[0]!='A' else 'B')+signature[1:]
                self.credentials=SimpleNamespace(id_token=token,token='synthetic-access-token',
                    granted_scopes=['openid'],refresh_token=None)
        return Exchange()


def journey(db,port,owner_conn,runtime_password,pairer_password):
    from local_pilot_preflight import check_environment
    from nexus_adaptacao.google_integration_runtime import build_ceremony,build_storage_dependencies
    from nexus_adaptacao.google_operator_ceremony_admin import PrivateCeremonyOperator,AUTHORIZE
    from nexus_adaptacao.google_operator_identification_pg import PostgresOperatorIdentificationStore
    from nexus_adaptacao import google_operator_login_pg as login,google_operator_identification_pg as ident
    from nexus_adaptacao import google_operator_candidate_pg as candidate,google_operator_candidate_approval_pg as approval

    with owner_conn.transaction():
        owner_conn.execute(login.SCHEMA_SQL)
        owner_conn.execute(ident.SCHEMA_SQL)
        owner_conn.execute(candidate.SCHEMA_SQL)
        owner_conn.execute(approval.SCHEMA_SQL)
        owner_conn.execute(GRANTS)
        owner_conn.execute(f'GRANT INSERT ({CANDIDATE_COLUMNS}) ON nexus_identification_v1.candidates TO {RUNTIME}')
    def dsn(role,password):
        return (f'postgresql://{role}:{quote(password,safe="")}@127.0.0.1:{port}/{db}'
                '?sslmode=require&require_auth=scram-sha-256')
    restricted_dsn=dsn(RUNTIME,runtime_password)
    pairer_dsn=dsn(PAIRER,pairer_password)
    env=dict(NEXUS_GOOGLE_ENROLLMENT_ENABLED='1',NEXUS_GOOGLE_ORIGIN='https://localhost',
             NEXUS_GOOGLE_CLIENT_ID='operator-fixture.apps.googleusercontent.com',
             NEXUS_GOOGLE_CLIENT_SECRET='synthetic-confidential-secret',
             NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN=restricted_dsn,
             NEXUS_GOOGLE_ENCRYPTION_KEY_B64=base64.b64encode(secrets.token_bytes(32)).decode(),
             NEXUS_GOOGLE_INDEX_KEY_B64=base64.b64encode(secrets.token_bytes(32)).decode())
    require(check_environment(env,localhost_tls=True,first_enrollment=True)['ok'],'preflight')
    issuer=FixtureIssuer(env['NEXUS_GOOGLE_CLIENT_ID'])
    app=build_ceremony(env,cert_fetch=issuer.certs,flow_factory=issuer.factory)
    pair_deps=build_storage_dependencies(env,dsn=pairer_dsn)
    private_operator=PrivateCeremonyOperator(administrative_store=PostgresOperatorIdentificationStore(
        pair_deps.connect,pair_deps.cipher,index_key=pair_deps.index_key))
    for source,role in ((restricted_dsn,RUNTIME),(pairer_dsn,PAIRER)):
        with psycopg.connect(source) as con:
            connected=con.execute('SELECT current_database(),current_user,ssl FROM pg_stat_ssl '
                                  'WHERE pid=pg_backend_pid()').fetchone()
            require(connected==(db,role,True),'role_or_tls')
            privileges=owner_conn.execute("SELECT has_any_column_privilege(%s,'nexus_operator_v1.bootstrap','INSERT'),"
                    "has_any_column_privilege(%s,'nexus_operator_v1.principals','INSERT')",(role,role)).fetchone()
            require(privileges==(False,False),'promotion_grant')
    # Disallow any Google HTTP, including an accidental redirect follow or token request.
    with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('provider_http')), \
         patch('requests.sessions.Session.send',side_effect=AssertionError('provider_http')):
        def begin_attempt(cookies):
            response,body=dispatch(app,'/operator/identify',cookies)
            require(response['status']==200,'identify_get')
            csrf=json.loads(body)['csrf_token']
            return dispatch(app,'/operator/enroll/identify-start',cookies,csrf=csrf)
        for outcome in ('bad_nonce','bad_signature','valid','revoked_insert'):
            cookies={}
            response,body=dispatch(app,'/operator/enroll',cookies)
            match=re.search(rb'<textarea id="pairing-id" [^>]*>([0-9a-f]{64})</textarea>',body)
            require(response['status']==200 and match,'pairing')
            if outcome=='bad_nonce':
                require(begin_attempt(cookies)[0]['status']==403,'unapproved_browser')
            private_operator.authorize(match[1].decode(),confirmation=AUTHORIZE)
            response,body=begin_attempt(cookies)
            require(response['status']==200,'authorized_start')
            target=urlsplit(json.loads(body)['redirect'])
            params=parse_qs(target.query)
            require(target.scheme=='https' and target.netloc=='accounts.google.com' and
                    params.get('redirect_uri')==['https://localhost/operator/identify/callback'] and
                    params.get('scope')==['openid'] and params.get('client_id')==[env['NEXUS_GOOGLE_CLIENT_ID']],
                    'openid_redirect')
            if outcome=='revoked_insert':
                owner_conn.execute(f'REVOKE INSERT ({CANDIDATE_COLUMNS}) ON nexus_identification_v1.candidates FROM {RUNTIME}')
            state=params['state'][0]
            code=secrets.token_urlsafe(24)
            issuer.pending[state]=(params,code,outcome)
            query=urlencode({'state':state,'code':code,'iss':'https://accounts.google.com','scope':'openid'})
            callback='/operator/identify/callback'
            finished,body=dispatch(app,callback,cookies,query=query)
            if outcome=='valid':
                require(finished['status']==200 and b'Aguardando' in body,'verified_candidate')
            else:
                require(finished['status']==403,'invalid_or_revoked_'+outcome)
            expected=1 if outcome in ('valid','revoked_insert') else 0
            require(owner_conn.execute('SELECT count(*) FROM nexus_identification_v1.candidates').fetchone()==(expected,),
                    'candidate_count_'+outcome)
            require(dispatch(app,callback,cookies,query=query)[0]['status']==403,'one_use_callback')
    for table in ('nexus_operator_v1.bootstrap','nexus_operator_v1.principals','nexus_operator_v1.sessions',
                  'nexus_identification_v1.candidate_approvals'):
        require(owner_conn.execute(sql.SQL('SELECT count(*) FROM {}').format(
            sql.Identifier(*table.split('.')))).fetchone()==(0,),'no_account_or_authority')
    require(issuer.exchange_count==4 and not issuer.pending,'no_exchange_on_replays')
    return {'identify_get':200,'start_before_private_pairing':403,'start_after_test_pairing':200,
            'redirect_prepared_not_followed':True,'scope':'openid','real_google_http':0,
            'signed_fixture_callback':200,'candidate_count':1,'principals_sessions_approvals':0,
            'wrong_nonce':403,'wrong_signature':403,'candidate_insert_revoked':403,'replayed_callbacks':403,
            'client_and_subject':'synthetic_fixtures'}


def rehearse(args):
    require(os.geteuid()!=0 and os.getuid()==os.geteuid(),'unprivileged_user_required')
    os.umask(0o077)
    root=Path(tempfile.mkdtemp(prefix='nexus-oidc-rehearsal-',dir='/tmp'))
    db='nexus_rehearsal_'+secrets.token_hex(16)
    owner_pw=secrets.token_urlsafe(32)
    runtime_pw=secrets.token_urlsafe(32)
    pairer_pw=secrets.token_urlsafe(32)
    facts={}
    try:
        port=create_cluster(root,db,owner_pw)
        params=dict(user=OWNER,password=owner_pw,host=str(root),port=port,
                    require_auth='scram-sha-256',autocommit=True,connect_timeout=3)
        with psycopg.connect(dbname='postgres',**params) as boot:
            directory,role=boot.execute("SELECT current_setting('data_directory'),current_user").fetchone()
            require(Path(directory).resolve()==(root/'data').resolve() and role==OWNER,'wrong_cluster')
            for user,password in ((RUNTIME,runtime_pw),(PAIRER,pairer_pw)):
                boot.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
                    'NOREPLICATION NOBYPASSRLS PASSWORD {}').format(sql.Identifier(user),sql.Literal(password)))
            boot.execute(sql.SQL('CREATE DATABASE {} OWNER {} TEMPLATE template0').format(
                sql.Identifier(db),sql.Identifier(OWNER)))
            query='SELECT oid,pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s'
            identity=boot.execute(query,(db,)).fetchone()
            require(identity and identity[0]>0 and identity[1]==OWNER,'database_identity')
            try:
                boot.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(sql.Identifier(db)))
                boot.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {},{}').format(
                    sql.Identifier(db),sql.Identifier(RUNTIME),sql.Identifier(PAIRER)))
                with psycopg.connect(dbname=db,**params) as con:
                    facts=journey(db,port,con,runtime_pw,pairer_pw)
                    try:
                        with con.transaction():
                            con.execute('CREATE TABLE public.rollback_canary (only_test integer)')
                            raise InterruptedError()
                    except InterruptedError:
                        pass
                    require(con.execute("SELECT to_regclass('public.rollback_canary')").fetchone()==(None,),
                            'transaction_rollback')
            finally:
                require(boot.execute(query,(db,)).fetchone()==identity,'cleanup_identity')
                boot.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(db)))
                require(boot.execute(query,(db,)).fetchone() is None,'database_retained')
    finally:
        data=root/'data'
        if (data/'postmaster.pid').exists():
            control('pg_ctl','-D',data,'-m','fast','-w','stop')
        require(not (data/'postmaster.pid').exists(),'cluster_still_running')
        require(root.parent==Path('/tmp') and root.name.startswith('nexus-oidc-rehearsal-')
                and root.stat().st_uid==os.getuid(),'unsafe_cleanup')
        shutil.rmtree(root)
    require(not root.exists(),'directory_retained')
    return dict(facts,ephemeral_cluster_removed=True,exclusive_database_removed=True,
                transaction_rollback_verified=True,cluster_owner_unprivileged=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--repo',type=Path,required=True)
    args=parser.parse_args()
    sys.path[:0]=[str(args.repo/'scripts'),str(args.repo/'nexus_integrado'),str(args.repo/'nexus_integrado/tests')]
    try:
        print(json.dumps(dict(rehearse(args),success=True),sort_keys=True))
    except Exception as exc:
        print(json.dumps({'success':False,'error_type':type(exc).__name__,
                          'error':'isolated_ceremony_failed'}))
        raise SystemExit(1)
