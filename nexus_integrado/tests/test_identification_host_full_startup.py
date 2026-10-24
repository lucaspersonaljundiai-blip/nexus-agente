"""Real full-module import, clean subprocess; no AST extraction or app mocks.

Partial snapshots may supply only seven pinned dependencies through the explicit
NEXUS_OFFLINE_HOST_DEPENDENCIES directory. A full source tree needs no fallback.
No ambient service settings, secrets, network, PG, writes or child processes.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

DEPENDENCIES = {
    'family_contacts_pg.py': '7d1fc29373310ec8356a96e876e8dc9c9ac7f0eb',
    'family_pilot_pg.py': 'd0d3826b10cc8d3096f161f95d98e12026012978',
    'family_pilot_send_once.py': '90cb8ec3049cd90c4eadf45f64f7bf0e59f5b99c',
    'family_pilot_buttons.py': 'b3389231e21be40f8361226c208a542438361317',
    'integration_envelope.py': 'fd8c642ea95e193be245499b7383330ad4504242',
    'meta_webhook_handshake.py': '9337f7da6521c74c1d494a62cb533ef9773c8f95',
    'meta_config_startup_audit.py': 'f1f7d856f7991f95429663d6015d0c4856df8271',
}

# This script imports the WHOLE actual host after installing process-local guards.
# An attempted effect is recorded even when application code catches its error.
CHILD = r'''
import hashlib, importlib, importlib.abc, importlib.util, io, json, logging, os, pathlib, sys
sys.dont_write_bytecode = True
source, dependencies, mode, manifest = sys.argv[1:]
manifest = json.loads(manifest)
sys.path.insert(0, source)
settings = {}
if mode == 'explicit-disabled':
    settings = {name:'0' for name in (
      'NEXUS_META_STARTUP_AUDIT','NEXUS_META_DB_PREFLIGHT','NEXUS_FAMILY_SMOKE_ENABLED',
      'NEXUS_FAMILY_PG_SMOKE_ENABLED','NEXUS_FAMILY_WINDOW_SMOKE_ENABLED',
      'NEXUS_MEDICAL_RECORD_SMOKE_ENABLED','NEXUS_FAMILY_SIGNED_PG_SMOKE_ENABLED',
      'NEXUS_META_INVITE_TEMPLATE_PROBE','NEXUS_META_STARTUP_ONE_SHOT',
      'NEXUS_META_REPLY_ONE_SHOT_ENABLED','NEXUS_META_OUTBOUND_OPERATOR_APPROVAL',
      'NEXUS_PUBLISHED_INTEGRATION_PG_SMOKE','NEXUS_GOOGLE_OAUTH_ENABLED')}
elif mode == 'incomplete-google':
    settings = {'NEXUS_GOOGLE_OAUTH_ENABLED':'1',
                'NEXUS_GOOGLE_CLIENT_SECRET':'SYNTHETIC_DO_NOT_LOG_89357'}
os.environ.clear()
os.environ.update(settings)
violations=[]
def audit(event, args):
    forbidden = event.startswith(('socket.', 'subprocess.', 'sqlite3.')) or event in (
        'os.system','os.fork','os.posix_spawn','os.remove','os.rename','os.mkdir','os.rmdir')
    if event == 'open':
        mode, flags = args[1:3]
        forbidden = bool((isinstance(mode,str) and any(c in mode for c in 'wax+')) or
                         (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND)))
    if event == 'import' and str(args[0]).split('.')[0] in ('psycopg','psycopg2','pg8000'):
        forbidden = True
    if forbidden:
        violations.append(event)
        raise RuntimeError('Offline startup effect forbidden')
sys.addaudithook(audit)
class NoDatabaseDriver(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('psycopg','psycopg2','pg8000'):
            violations.append('database_driver_import')
            raise RuntimeError('Database driver forbidden in offline startup')
sys.meta_path.insert(0,NoDatabaseDriver())
if mode == 'guard-selfcheck':
    import socket, subprocess
    for action in (lambda: socket.socket(), lambda: subprocess.Popen(['never-run']),
                   lambda: open('/tmp/nexus-host-startup-must-not-exist','w'),
                   lambda: importlib.import_module('psycopg')):
        try: action()
        except (RuntimeError, ModuleNotFoundError): pass
    assert 'socket.__new__' in violations and 'subprocess.Popen' in violations and 'open' in violations, violations
    assert 'database_driver_import' in violations or 'import' in violations, violations
    print(json.dumps({'guarded':True}));raise SystemExit(0)
import nexus_adaptacao
package = pathlib.Path(nexus_adaptacao.__file__).parent
# A MetaPathFinder provides ONLY missing, hash-pinned modules, not arbitrary files.
import importlib.abc, importlib.util
class PinnedFallback(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        prefix = 'nexus_adaptacao.'
        if not fullname.startswith(prefix):return None
        filename = fullname[len(prefix):] + '.py'
        if filename not in manifest or (package/filename).exists():return None
        p = pathlib.Path(dependencies)/filename
        data = p.read_bytes()
        actual = hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
        assert actual == manifest[filename], 'Unverified fallback dependency'
        return importlib.util.spec_from_file_location(fullname,p)
sys.meta_path.insert(0,PinnedFallback())
for filename, expected in manifest.items():
    p=package/filename
    if not p.exists():p=pathlib.Path(dependencies)/filename
    data=p.read_bytes()
    assert hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==expected
logs=io.StringIO();handler=logging.StreamHandler(logs);logging.getLogger().addHandler(handler)
calls=[]
required={('nexus_adaptacao.meta_config_startup_audit','emit_once'),
          ('nexus_adaptacao.meta_config_startup_audit','emit_database_once'),
          ('nexus_adaptacao.meta_webhook_wsgi','_operator_approved_one_shot_on_start'),
          ('nexus_adaptacao.google_integration_runtime','audit_configuration')}
def profile(frame,event,arg):
    pair=(frame.f_globals.get('__name__'),frame.f_code.co_name)
    if event=='call' and pair in required:calls.append(pair)
sys.setprofile(profile)
host=importlib.import_module('nexus_adaptacao.meta_webhook_wsgi')
sys.setprofile(None)
assert set(calls)==required and len(calls)==4,calls
assert pathlib.Path(host.__file__).resolve()==(package/'meta_webhook_wsgi.py').resolve()
from nexus_adaptacao import google_integration_runtime as runtime
assert runtime.application.identification is None
routes={**runtime.ROUTES, **runtime.WRITE_ENROLLMENT_ROUTES, **{p:'GET' for p in runtime.IDENTIFICATION_ROUTES},
        '/healthz':'GET','/webhooks/whatsapp':'POST','/operator/identify/approve':'POST'}
statuses={}
for path,method in routes.items():
    responses=[]
    body=b''.join(host.application({'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':''},
                                  lambda status,headers:responses.append((status,headers))))
    assert len(responses)==1
    status=int(responses[0][0].split()[0]);statuses[path]=status
    assert status == (200 if path=='/healthz' else 404 if path.endswith('/approve') else 503),(path,status)
    assert not any(name.lower()=='set-cookie' for name,_ in responses[0][1])
    assert b'SYNTHETIC_DO_NOT_LOG_89357' not in body
assert 'SYNTHETIC_DO_NOT_LOG_89357' not in logs.getvalue()
assert 'NEXUS_GOOGLE_RUNTIME' in logs.getvalue()
if mode == 'incomplete-google':
    diagnostic_lines=[line.split('NEXUS_GOOGLE_RUNTIME ',1)[1] for line in logs.getvalue().splitlines() if 'NEXUS_GOOGLE_RUNTIME ' in line]
    assert len(diagnostic_lines)==1
    diagnostic=json.loads(diagnostic_lines[0])
    assert diagnostic['enabled'] is True
    assert diagnostic['missing_settings']
    assert 'NEXUS_GOOGLE_CLIENT_SECRET' not in diagnostic['missing_settings']
    assert set(diagnostic['missing_settings']) == set(runtime._REQUIRED)-{'NEXUS_GOOGLE_CLIENT_SECRET'}
    assert diagnostic['google_connected'] is False
assert not violations,violations
print(json.dumps({'hooks':len(calls),'routes':statuses,'effects':violations,'full_import':True}))
'''


class FullHostStartupTests(unittest.TestCase):
    def run_child(self, mode):
        source = Path(__file__).resolve().parents[1]
        fallback = os.environ.get('NEXUS_OFFLINE_HOST_DEPENDENCIES', str(source/'nexus_adaptacao'))
        # Never pass parent NEXUS/PG/cloud settings or secrets to the subprocess.
        result = subprocess.run([sys.executable,'-I','-B','-c',CHILD,str(source),fallback,mode,
                                 json.dumps(DEPENDENCIES)],
                                env={'PATH':os.defpath},capture_output=True,text=True,timeout=20)
        self.assertEqual(0,result.returncode,result.stderr)
        return json.loads(result.stdout)
    def test_full_import_default_closed_and_no_effects(self):
        self.assertTrue(self.run_child('default')['full_import'])
    def test_full_import_explicit_disabled_gates(self):
        self.assertEqual(4,self.run_child('explicit-disabled')['hooks'])
    def test_incomplete_google_config_never_fetches_or_logs_synthetic_secret(self):
        self.assertEqual([],self.run_child('incomplete-google')['effects'])
    def test_subprocess_guards_fail_closed(self):
        self.assertTrue(self.run_child('guard-selfcheck')['guarded'])

if __name__=='__main__':unittest.main()
