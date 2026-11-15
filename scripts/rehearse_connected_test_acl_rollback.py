"""Owner-authorized rehearsal only: pinned SQL, fixed test target, no COMMIT path."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
BUNDLE=ROOT/'tools/twohour_pg_validation/activation/CURRENT_TARGET_CONNECTED_REHEARSAL_ROLLBACK_ONLY.sql'
BUNDLE_SHA='5ab177b41247c7bae0da26a86e5468bb45a5e121906f97473aa27053675d1c91'
SERVICE='srv-dbqjc0ec6qcc73fh2mag'
FLAG='--owner-authorized-test-acl-rollback-only'
HOST='dpg-dbqggalbedkc73dhkn30-a'
SUCCESS='CONNECTED_REHEARSAL_ROLLBACK_VERIFIED'

def load_bundle():
    raw=BUNDLE.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=BUNDLE_SHA:
        raise PermissionError('Pinned rehearsal required')
    text=raw.decode()
    if re.search(r'(?m)^COMMIT\s*;',text) or len(re.findall(r'(?m)^BEGIN;',text))!=1:
        raise PermissionError('Only rollback rehearsal allowed')
    return text

def execute(config,client,text,*,read_only_diagnostics=False,success_marker=SUCCESS):
    if (config.get('dbname')!='nexus_whatsapp_inbox_teste' or config.get('user')!='nexus_inbox_teste'
        or config.get('host') not in (HOST,HOST+'.virginia-postgres.render.com')
        or config.get('port','5432')!='5432' or not config.get('password')
        or set(config)-{'dbname','user','host','port','password','sslmode'}):
        raise PermissionError('Fixed test target required')
    if any('\n' in value or '\r' in value for value in config.values()):
        raise PermissionError('Invalid connection field')
    def escaped(value):return value.replace('\\','\\\\').replace(':','\\:')
    with tempfile.TemporaryDirectory(prefix='nexus-rollback-passfile-') as name:
        password_file=Path(name)/'pgpass'
        descriptor=os.open(password_file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(descriptor,'w') as out:
            out.write(':'.join(escaped(config[k]) for k in ('host','port','dbname','user','password'))+'\n')
        child={'PATH':str(Path(client).parent)+os.pathsep+os.defpath,'LANG':'C.UTF-8',
          'PGHOST':config['host'],'PGPORT':config['port'],'PGDATABASE':config['dbname'],
          'PGUSER':config['user'],'PGPASSFILE':str(password_file),'PGSSLMODE':'require',
          'PGREQUIREAUTH':'scram-sha-256','PGCONNECT_TIMEOUT':'5','PGAPPNAME':'nexus-owner-rollback-rehearsal',
          'PGOPTIONS':'-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=10000'}
        if read_only_diagnostics:
            child['PGOPTIONS']+=' -c default_transaction_read_only=on'
        version=subprocess.run([client,'--version'],env=child,capture_output=True,text=True,timeout=5)
        if version.returncode or not re.fullmatch(r'psql \(PostgreSQL\) 18\.\d+\s*',version.stdout):
            raise PermissionError('PostgreSQL18 client required')
        # No URI/password argv, no user .psqlrc, no echo, no log forwarding/retry.
        result=subprocess.run([client,'-X','-q','-v','ON_ERROR_STOP=1','-v','VERBOSITY=sqlstate'],input=text,
          env=child,capture_output=True,text=True,timeout=45)
        if read_only_diagnostics:
            state=re.search(r'(?:ERROR|FATAL):\s+([0-9A-Z]{5})(?:\s|$)',result.stderr)
            markers=[line for line in result.stdout.splitlines() if line in ('READONLY_PSQL_CONNECTED','READONLY_PSQL_CATALOG_FINGERPRINTED','READONLY_PSQL_FINISHED')]
            return {'returncode':result.returncode,'sqlstate':state.group(1) if state else None,'markers':markers}
        return result.returncode==0 and result.stdout.splitlines().count(success_marker)==1

def main():
    stage='authorization_and_inputs'
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=SERVICE:
            raise PermissionError()
        text=load_bundle()
        client=shutil.which('psql')
        if not client:raise PermissionError('Client unavailable')
        from psycopg.conninfo import conninfo_to_dict
        config=conninfo_to_dict(os.environ.pop('PILOT_DATABASE_ADMIN_DSN'))
        config.setdefault('port','5432')
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        stage='protected_rehearsal'
        verified=execute(config,client,text)
        result={'status':'ROLLED_BACK_CATALOG_VERIFIED' if verified else 'NOT_VERIFIED_NO_RETRY',
          'connected_rehearsal_attempted':True,'permanent_application_authorized':False,
          'provider_called':False,'pilot_started':False,'retry_allowed':False,'stage':stage}
    except Exception:
        result={'status':'NOT_VERIFIED_NO_RETRY','stage':stage,'provider_called':False,
          'pilot_started':False,'retry_allowed':False}
    print('CONNECTED_TEST_ACL_ROLLBACK '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='ROLLED_BACK_CATALOG_VERIFIED' else 1

if __name__=='__main__':raise SystemExit(main())
