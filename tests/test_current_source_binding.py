import sys,unittest,tempfile,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'private_maintenance'))
from source_binding import verify_source_binding
class SourceBinding(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'private_maintenance').mkdir();(self.root/'nexus_integrado/nexus_adaptacao').mkdir(parents=True)
        self.path=self.root/'private_maintenance/source.py';self.path.write_bytes(b'x=1\r\n');data=self.path.read_bytes()
        self.manifest=dict(state='REMOTE_BYTES_VERIFIED_NOT_DEPLOYMENT_APPROVAL',source_commit='a'*40,verified_python_files=1,files={'private_maintenance/source.py':dict(sha256=hashlib.sha256(data).hexdigest(),git_blob=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest())})
    def verify(self,commit='a'*40):return verify_source_binding(self.root,self.manifest,deployment_commit=commit)
    def test_exact_bytes_pass_without_run_authority(self):self.assertFalse(self.verify()['run_authorized'])
    def test_different_deploy_commit_refused(self):
        with self.assertRaises(PermissionError):self.verify('b'*40)
    def test_line_ending_change_refused(self):
        self.path.write_bytes(b'x=1\n')
        with self.assertRaises(PermissionError):self.verify()
    def test_added_source_refused(self):
        (self.root/'private_maintenance/extra.py').write_text('pass')
        with self.assertRaises(PermissionError):self.verify()
    def test_symlink_source_refused(self):
        other=self.root/'elsewhere';other.write_bytes(self.path.read_bytes());self.path.unlink();self.path.symlink_to(other)
        with self.assertRaises(PermissionError):self.verify()
    def test_empty_inventory_refused(self):
        self.manifest['files']={};self.manifest['verified_python_files']=0
        with self.assertRaises(PermissionError):self.verify()
if __name__=='__main__':unittest.main()
