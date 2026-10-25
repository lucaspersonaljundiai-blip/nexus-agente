"""Reproduce named offline tests in a clean isolated subprocess.

Hashes fix the reviewed inputs, not trust in their author or a security sandbox.
No downloads, database connection, package installation or provider call.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[2]
MANIFEST=Path(__file__).with_name('first_change_offline_sources.json')


def materialize(root,target,entries):
    for name,expected in entries.items():
        path=Path(name)
        if path.is_absolute() or '..' in path.parts or not path.parts:
            raise ValueError('Invalid source path')
        source=root/path
        if source.is_symlink():raise ValueError('Symlink source refused')
        data=source.read_bytes()
        actual=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
        if actual!=expected:raise ValueError('Source hash mismatch: '+name)
        dest=target/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)


def main():
    entries=json.loads(MANIFEST.read_text())['git_blobs']
    with tempfile.TemporaryDirectory(prefix='nexus-offline-') as folder:
        target=Path(folder);materialize(ROOT,target,entries)
        code="""
import sys,unittest
from pathlib import Path
root=Path(sys.argv[1])
sys.path[:0]=[str(root/'nexus_integrado'),str(root/'nexus_integrado/tests'),str(root/'tools/morpheus_lab')]
names=['test_morpheus_change_claim_v2','test_morpheus_change_finalize_v2','test_google_shared_occupancy_projection','test_google_create_origin_release','test_morpheus_change_evidence','test_verify_first_change_pg']
r=unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(names))
if any(name.startswith('trinity') for name in sys.modules):raise AssertionError('Unexpected external fixture')
raise SystemExit(not r.wasSuccessful())
"""
        return subprocess.run([sys.executable,'-I','-B','-c',code,str(target)],cwd=target,check=False).returncode

if __name__=='__main__':sys.exit(main())
