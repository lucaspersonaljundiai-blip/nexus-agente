import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from write_test_scope_transaction import stage_renewal
from test_test_write_scope_renewal_plan import RenewalPlan
from test_next_pilot_scope_plan import ScopePlanTests
from nexus_adaptacao.google_oauth_pg_storage import _digest, _json
from unittest.mock import MagicMock
import unittest

class AtomicStage(unittest.TestCase):
    def setUp(self):
        fixture=RenewalPlan();fixture.setUp();self.args=fixture.args
        crypto=ScopePlanTests();crypto.setUp();self.cipher,self.index=crypto.cipher,crypto.index
        p=self.args['policy'];f=self.args['fields']
        ph=_digest(self.index,'google-write-policy-binding-v1',list(f.values()))
        payload=dict(f,policy_ref=p.policy_ref,consent_ref=p.consent_ref,credential_ref=p.credential_ref)
        self.policyrow=(p.revision,p.valid_until,True,True,False,False,False,False,False,False,*self.cipher.seal('google-write-policy-v1',ph,_json(payload)))
        a=self.args['approved']
        self.rows=[('read committed',),(a.source_ref,a.revision,None,None),self.policyrow,(True,),(self.args['now'],),(3,),(1,)]
    def execute(self):
        cur=MagicMock();cur.fetchone.side_effect=self.rows
        return cur,lambda:stage_renewal(cur,cipher=self.cipher,index=self.index,**self.args)
    def test_valid_stage_preserves_policy_envelope_and_never_commits(self):
        cur,run=self.execute();r=run()
        self.assertEqual(r['policy_revision'],3)
        statements=[x.args[0] for x in cur.execute.call_args_list]
        self.assertEqual(sum(s.startswith('UPDATE ') for s in statements),1)
        self.assertEqual(sum(s.startswith('INSERT ') for s in statements),1)
        self.assertFalse(any('COMMIT' in s for s in statements))
        self.assertNotIn('ciphertext=',next(s for s in statements if s.startswith('UPDATE ')))
    def test_changed_head_denied_before_mutation(self):
        self.rows[1]=('foreign',99,None,None);cur,run=self.execute()
        with self.assertRaises(PermissionError):run()
        self.assertFalse(any(x.args[0].startswith(('UPDATE ','INSERT ')) for x in cur.execute.call_args_list))
    def test_existing_scope_denied_before_mutation(self):
        self.rows[3]=(False,);cur,run=self.execute()
        with self.assertRaises(PermissionError):run()
        self.assertFalse(any(x.args[0].startswith(('UPDATE ','INSERT ')) for x in cur.execute.call_args_list))
    def test_lost_cas_never_inserts_scope(self):
        self.rows[5]=None;cur,run=self.execute()
        with self.assertRaises(PermissionError):run()
        self.assertFalse(any(x.args[0].startswith('INSERT ') for x in cur.execute.call_args_list))
    def test_unchanged_revision_trigger_denied(self):
        self.rows[5]=(2,);cur,run=self.execute()
        with self.assertRaises(PermissionError):run()
    def test_foreign_ciphertext_denied(self):
        self.rows[2]=self.policyrow[:-1]+(b'wrong',);cur,run=self.execute()
        with self.assertRaises(Exception):run()
        self.assertFalse(any(x.args[0].startswith(('UPDATE ','INSERT ')) for x in cur.execute.call_args_list))

if __name__=='__main__':unittest.main()
