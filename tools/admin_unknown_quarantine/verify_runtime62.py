"""Offline source pin check before importing disposable fixture reset helpers."""
import hashlib,json,os
from pathlib import Path
BASE='62b86a8ca43f1e6c5c3915527852718b5ce2ecc3'

def verify(root):
 root=Path(root).resolve();manifest=json.loads(Path(__file__).with_name('runtime62-source-map.json').read_text())
 for prefix,directory in (('private','private_maintenance'),('runtime','nexus_integrado/nexus_adaptacao')):
  actual={prefix+'/'+p.relative_to(root/directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/directory).rglob('*.py') if not p.name.startswith('test_') and '__pycache__' not in p.parts}
  expected={k:v for k,v in manifest.items() if k.startswith(prefix+'/')}
  if actual!=expected:raise PermissionError('Exact runtime62 source mismatch')
 return True
if __name__=='__main__':
 root=os.environ.get('NEXUS_QUARANTINE_SOURCE_ROOT',str(Path(__file__).resolve().parents[2]))
 verify(root);print('EXACT_RUNTIME62_SOURCE_MAP_PASS')
