import sys,io,os,base64,contextlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import apply_test_write_scope_renewal as entry
from unittest.mock import patch
import unittest
class TargetBoundary(unittest.TestCase):
    def test_missing_flag_never_connects(self):
        with patch.object(sys,'argv',['entry']),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(entry.main(),1);connect.assert_not_called()
    def test_foreign_target_never_connects(self):
        env=dict(RENDER_SERVICE_ID=entry.scope.SERVICE,PILOT_DATABASE_ADMIN_DSN='host=foreign dbname=production user=owner',PILOT_BROWSER_ENCRYPTION_KEY_B64=base64.b64encode(b'e'*32).decode(),PILOT_BROWSER_INDEX_KEY_B64=base64.b64encode(b'i'*32).decode())
        with patch.object(sys,'argv',['entry',entry.FLAG]),patch.dict(os.environ,env,clear=True),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(entry.main(),1);connect.assert_not_called()
if __name__=='__main__':unittest.main()
