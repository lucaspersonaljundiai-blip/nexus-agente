"""Synthetic encrypted policy executor checks; no network or real credentials."""
from pathlib import Path
import copy
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import set_test_read_until_revoked as subject

BINDING=('synthetic-operator','synthetic-clinic','synthetic-calendar','synthetic-subject')


class Provider:
    def active(self): return 'render-v1',b'e'*32
    def get(self,key):
        if key!='render-v1': raise ValueError()
        return b'e'*32


class Database:
    def __init__(self,cipher,index):
        self.target=(True,True,True)
        self.active=True
        self.count=0
        self.updates=0
        self.unknown=False
        principal=dict(issuer='https://accounts.google.com',subject=BINDING[3],
            operator_id=BINDING[0],clinic_id=BINDING[1],calendar_id=BINDING[2],google_link_authorized=True)
        policy=dict(operator_id=BINDING[0],clinic_id=BINDING[1],calendar_id=BINDING[2],
            google_account=BINDING[3],professional_id='profissional-piloto',
            unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
        pkey=subject._digest(index,'calendar-read-policy-binding',list(BINDING))
        skey=subject.hmac.digest(index,subject._json(['nexus-operator-index-v1','subject',
            ['https://accounts.google.com',BINDING[3]]]),'sha256')
        self.principal=cipher.seal('operator-principal',skey,json.dumps(principal).encode())
        self.row=(7,True,True,False,False,True,*cipher.seal('calendar-read-policy',pkey,json.dumps(policy).encode()))
        self.continuous=False
    def connect(self):
        self.count+=1
        return Connection(self)


class Connection:
    autocommit=False
    def __init__(self,db):
        self.db=db
        self.row=copy.deepcopy(db.row)
        self.continuous=db.continuous
        self.result=None
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def cursor(self): return self
    def close(self): pass
    def rollback(self):
        self.row=copy.deepcopy(self.db.row)
        self.continuous=self.db.continuous
    def commit(self):
        if self.db.unknown: raise RuntimeError('synthetic-private-commit-error')
        self.db.row=copy.deepcopy(self.row)
        self.db.continuous=self.continuous
    def execute(self,sql,params=()):
        if sql.startswith('SET '): self.result=None
        elif sql.startswith('SELECT current_database()'): self.result=self.db.target
        elif 'FROM nexus_operator_v1.principals' in sql:
            self.result=(self.db.active,*self.db.principal)
        elif sql.startswith('SELECT revision,read_authorized'): self.result=self.row
        elif sql.startswith('UPDATE nexus_calendar_policy_v1.policies'):
            self.db.updates+=1
            self.row=(self.row[0]+1,*self.row[1:5],False,*self.row[6:])
            self.continuous=True
            self.result=(self.row[0],True,True,True,False,False)
        elif sql.startswith('SELECT revision,valid_until='):
            self.result=(self.row[0],self.continuous,*self.row[1:5])
        else: raise AssertionError(sql)
    def fetchone(self): return self.result


class PolicyExecutorTests(unittest.TestCase):
    def setUp(self):
        self.patch=patch.object(subject,'APPROVED_TEST_BINDING',BINDING)
        self.patch.start();self.addCleanup(self.patch.stop)
        self.cipher=subject.EnvelopeCipher(Provider())
        self.index=b'i'*32
        self.db=Database(self.cipher,self.index)
    def run_policy(self,commit=False):
        return subject.update_policy(self.db.connect,self.cipher,self.index,commit=commit)
    def test_rehearsal_rolls_back_and_checks_original_row(self):
        before=self.db.row
        r=self.run_policy()
        self.assertEqual(r['outcome'],'POLICY_REHEARSAL_ROLLED_BACK')
        self.assertEqual(self.db.row,before)
        self.assertFalse(self.db.continuous)
        self.assertEqual(self.db.count,2)
    def test_apply_commits_and_independently_reads_back_without_changing_flags(self):
        flags=self.db.row[1:5]
        r=self.run_policy(commit=True)
        self.assertEqual(r['outcome'],'READ_UNTIL_REVOKED_COMMITTED_AND_READ_BACK')
        self.assertEqual(self.db.row[1:5],flags)
        self.assertEqual(self.db.count,2)
        self.assertFalse(r['operator_session_extended'])
        self.assertFalse(r['google_scopes_changed'])
    def test_wrong_target_or_inactive_principal_never_updates(self):
        self.db.target=(False,True,True)
        self.assertEqual(self.run_policy(True)['outcome'],'REJECTED_NO_COMMIT')
        self.db.target=(True,True,True);self.db.active=False
        self.assertEqual(self.run_policy(True)['outcome'],'REJECTED_NO_COMMIT')
        self.assertEqual(self.db.updates,0)
    def test_denied_paused_revoked_or_unexpired_policy_never_updates(self):
        for position,value in ((1,False),(2,False),(3,True),(4,True),(5,False)):
            old=self.db.row;row=list(old);row[position]=value;self.db.row=tuple(row)
            self.assertEqual(self.run_policy(True)['outcome'],'REJECTED_NO_COMMIT')
            self.db.row=old
        self.assertEqual(self.db.updates,0)
    def test_tampered_policy_and_principal_fail_closed(self):
        old=self.db.row;self.db.row=(*old[:-1],b'invalid-envelope')
        self.assertEqual(self.run_policy(True)['outcome'],'REJECTED_NO_COMMIT')
        self.db.row=old;self.db.principal=(*self.db.principal[:2],b'invalid-envelope')
        self.assertEqual(self.run_policy(True)['outcome'],'REJECTED_NO_COMMIT')
        self.assertEqual(self.db.updates,0)
    def test_uncertain_commit_is_reported_without_retry_or_private_errors(self):
        self.db.unknown=True
        r=self.run_policy(True)
        self.assertEqual(r['outcome'],'UNKNOWN_RECONCILE_NO_RETRY')
        self.assertEqual(self.db.count,1)
        self.assertEqual(self.db.updates,1)
        self.assertNotIn('synthetic-private',repr(r))


if __name__=='__main__': unittest.main()
