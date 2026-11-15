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

class SessionBoundary(unittest.TestCase):
    def setUp(self):
        from datetime import timedelta
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        f=fixtures.ScopePlanTests();f.setUp();self.f=f;self.expiry=f.now+timedelta(hours=1)
        store=PostgresOperatorLoginStore(lambda:None,f.cipher,index_key=f.index)
        session_hash=b's'*32
        self.data=dict(context=dict(session_id='S'*43,operator_id=f.fields['operator_id'],clinic_id=f.fields['clinic_id'],calendar_id=f.fields['calendar_id'],expected_google_account=f.fields['google_account'],csrf_token='C'*43,expires_at=self.expiry.isoformat()),authenticated_at=f.now.isoformat(),revoked=False,google_link_authorized=True)
        self.session_hash=session_hash
    def run_session(self,*,count=1):
        from unittest.mock import patch
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        f=self.f;raw=f.rows();scoped=dict(f.fields,professional_id='profissional-piloto',unit_id='unidade-piloto')
        ph=_digest(f.index,'google-write-policy-binding-v1',list(scoped.values()))
        payload=dict(scoped,policy_ref='policy',consent_ref='consent',credential_ref=raw[3][0].hex())
        row=(1,f.now,True,True,False,False,False,False,False,False,*f.seal('google-write-policy-v1',ph,payload))
        cur=MagicMock();cur.fetchone.side_effect=[('read committed',),(f.now,),(True,),raw[0],raw[3],(True,),row,('config-placeholder',)]
        session=(self.session_hash,self.expiry,*f.seal('operator-session',self.session_hash,self.data))
        cur.fetchall.return_value=[session]*count
        approved=object()
        with patch.object(loader,'_decode_approved_row',return_value=approved):
            return loader.authenticated_inputs(cur,cipher=f.cipher,index=f.index,fields=f.fields)
    def test_current_session_and_real_credential_decode(self):self.assertEqual(self.run_session()['session_expires_at'],self.expiry)
    def test_revoked_session_refused(self):
        self.data['revoked']=True
        with self.assertRaises(PermissionError):self.run_session()
    def test_foreign_session_refused(self):
        self.data['context']['clinic_id']='foreign'
        with self.assertRaises(PermissionError):self.run_session()
    def test_expired_session_refused(self):
        from datetime import timedelta
        self.expiry=self.f.now-timedelta(seconds=1);self.data['context']['expires_at']=self.expiry.isoformat()
        with self.assertRaises(PermissionError):self.run_session()
    def test_ambiguous_sessions_refused(self):
        with self.assertRaises(PermissionError):self.run_session(count=2)
