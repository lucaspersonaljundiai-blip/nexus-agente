"""Prepare a verified temporary PG18 client, then run the authorized rehearsal once."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
SERVICE='srv-dbqjc0ec6qcc73fh2mag'
FLAG='--owner-authorized-test-acl-rollback-only'
LOCK=ROOT/'tools/twohour_pg_validation/pg18_environment_lock.json'
LOCK_SHA='f23f4dd1671da0f63142b969067f04fb856e5593f6d97b0891b5ca5236651994'
MAMBA_URL='https://micro.mamba.pm/api/micromamba/linux-64/latest'
MAMBA_SHA='9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b'

def main():
    stage='authorization'
    try:
        if sys.argv[1:] not in ([FLAG],['--inspect-client-transport-only'],['--owner-authorized-empty-private-structure']) or os.environ.get('RENDER_SERVICE_ID')!=SERVICE:
            raise PermissionError()
        raw=LOCK.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=LOCK_SHA:raise PermissionError()
        lock=json.loads(raw)
        if len(lock)!=29 or any(not p['url'].startswith('https://conda.anaconda.org/conda-forge/') for p in lock):raise PermissionError()
        clean={k:os.environ[k] for k in ('PATH','HOME','LANG','HTTP_PROXY','HTTPS_PROXY','NO_PROXY') if k in os.environ}
        clean['PIP_CONFIG_FILE']='/dev/null'
        stage='python_dependencies'
        subprocess.run([sys.executable,'-m','pip','install','--only-binary=:all:','--no-cache-dir','--index-url','https://pypi.org/simple','-r',str(ROOT/'nexus_integrado/requirements-hosted-demo.txt')],env=clean,capture_output=True,check=True,timeout=180)
        with tempfile.TemporaryDirectory(prefix='nexus-verified-pg18-client-') as name:
            directory=Path(name)
            stage='client_download'
            with urllib.request.urlopen(MAMBA_URL,timeout=45) as response:archive=response.read()
            if hashlib.sha256(archive).hexdigest()!=MAMBA_SHA:raise PermissionError()
            with tarfile.open(fileobj=io.BytesIO(archive),mode='r:bz2') as bundle:
                member=bundle.getmember('bin/micromamba')
                if not member.isfile():raise PermissionError()
                executable=directory/'micromamba'
                executable.write_bytes(bundle.extractfile(member).read())
                executable.chmod(0o700)
            explicit=directory/'explicit.txt'
            explicit.write_text('@EXPLICIT\n'+'\n'.join(p['url']+'#'+p['md5'] for p in lock)+'\n')
            prefix=directory/'pg18'
            cache=directory/'root'
            stage='client_install'
            subprocess.run([str(executable),'create','--no-rc','-r',str(cache),'-p',str(prefix),'--file',str(explicit),'-y'],env=clean,capture_output=True,check=True,timeout=180)
            stage='client_integrity'
            for package in lock:
                path=cache/'pkgs/https'/package['url'].removeprefix('https://')
                if hashlib.sha256(path.read_bytes()).hexdigest()!=package['sha256']:raise PermissionError()
            print('CONNECTED_ROLLBACK_CLIENT '+json.dumps({'status':'VERIFIED_PG18_CLIENT_READY','packages_sha256_verified':29}),flush=True)
            child={'PATH':str(prefix/'bin')+os.pathsep+os.environ.get('PATH',os.defpath),'LANG':'C.UTF-8',
              'RENDER_SERVICE_ID':SERVICE,'PILOT_DATABASE_ADMIN_DSN':os.environ['PILOT_DATABASE_ADMIN_DSN']}
            # The original invocation is authorized above; forward only fixed
            # command arguments selected by the three supported modes.
            if sys.argv[1:] == ['--inspect-client-transport-only']:
                stage='read_only_client_probe'
                script='inspect_connected_psql_transport.py'
                flag='--inspect-client-transport-only'
            elif sys.argv[1:] == ['--owner-authorized-empty-private-structure']:
                stage='owner_authorized_empty_private_structure'
                script='install_empty_private_test_structure.py'
                flag='--owner-authorized-empty-private-structure'
            elif sys.argv[1:] == [FLAG]:
                stage='authorized_rehearsal_once'
                script='rehearse_connected_test_acl_rollback.py'
                flag=FLAG
            else:
                raise PermissionError()
            result=subprocess.run([sys.executable,'-I',str(ROOT/'scripts'/script),flag],env=child,timeout=60)
            return result.returncode
    except Exception:
        print('CONNECTED_ROLLBACK_PREPARATION '+json.dumps({'status':'NOT_VERIFIED_NO_RETRY','stage':stage,'provider_called':False,'retry_allowed':False}),flush=True)
        return 1

if __name__=='__main__':raise SystemExit(main())
