import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import load_test_write_scope_inputs as loader
import test_next_pilot_scope_plan as fixtures
from datetime import datetime,timezone
from unittest.mock import MagicMock
import unittest

class AuthenticatedBoundary(unittest.TestCase):
    def setUp(self):
        f=fixtures.ScopePlanTests();f.setUp();self.cipher,self.index,self.fields=f.cipher,f.index,f.fields
        self.now=datetime.now(timezone.utc)
    def run_case(self,rows):
        cur=MagicMock();cur.fetchone.side_effect=rows
        with self.assertRaises(PermissionError):loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields,lock=True)
        sql=[c.args[0] for c in cur.execute.call_args_list]
        self.assertFalse(any(s.startswith(('INSERT ','UPDATE ','DELETE ','COMMIT')) for s in sql))
        return sql
    def test_wrong_isolation_denied(self):self.run_case([('repeatable read',)])
    def test_existing_pilot_authority_denied(self):self.run_case([('read committed',),(self.now,),(False,)])
    def test_missing_principal_denied(self):self.run_case([('read committed',),(self.now,),(True,),None])
    def test_inactive_principal_denied(self):self.run_case([('read committed',),(self.now,),(True,),(b'x'*32,False,'key',b'n'*12,b'cipher')])
    def test_secondary_transaction_is_never_opened(self):
        sql=self.run_case([('read committed',),(self.now,),(True,),None])
        self.assertTrue(any('NOWAIT' in s for s in sql))

if __name__=='__main__':unittest.main()
