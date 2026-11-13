import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
import json
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import renew_expired_test_policy_once as r

class Provider:
    def active(self): return 'render-v1', b'x'*32
    def get(self, key):
        if key != 'render-v1': raise ValueError()
        return b'x'*32

class Cursor:
    def __init__(self, rows): self.rows=iter(rows); self.queries=[]
    def execute(self, q, params=None): self.queries.append(q)
    def fetchone(self): return next(self.rows)
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self,*args): pass

class Connection:
    autocommit=False
    def __init__(self, rows, commit_error=False):
        self.cur=Cursor(rows); self.commits=0; self.rollbacks=0; self.commit_error=commit_error
    def cursor(self): return self.cur
    def commit(self):
        self.commits+=1
        if self.commit_error: raise RuntimeError('synthetic secret must be redacted')
    def rollback(self): self.rollbacks+=1
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self,*args): pass

class RenewalTests(unittest.TestCase):
    def setUp(self):
        self.cipher=r.EnvelopeCipher(Provider()); self.index=b'i'*32
        b=r.APPROVED_TEST_BINDING
        self.payload=dict(operator_id=b[0],clinic_id=b[1],calendar_id=b[2],google_account=b[3],
                          professional_id='profissional-piloto',unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
        self.locator=r._digest(self.index,'calendar-read-policy-binding',list(b))
        self.now=datetime(2026,11,13,22,30,tzinfo=timezone.utc)
    def policy(self, flags=(True,True,False,False,True), payload=None):
        env=self.cipher.seal('calendar-read-policy',self.locator,json.dumps(self.payload if payload is None else payload).encode())
        return (1,*flags,*env)
    def call(self, con, check=None):
        connections=iter([con]+([] if check is None else [check])); calls=[]
        def connect(): calls.append(1); return next(connections)
        result=r.renew(connect,self.cipher,self.index)
        return result,calls
    def test_revocation_pause_no_consent_and_unexpired_never_update(self):
        for flags in [(True,True,False,True,True),(True,True,True,False,True),
                      (True,False,False,False,True),(True,True,False,False,False)]:
            con=Connection([(True,True,True),self.policy(flags)])
            result,_=self.call(con)
            self.assertEqual(result['outcome'],'REJECTED_NO_COMMIT')
            self.assertFalse(any(q.startswith('UPDATE') for q in con.cur.queries))
            self.assertEqual(con.commits,0)
    def test_wrong_encrypted_binding_never_updates(self):
        con=Connection([(True,True,True),self.policy(payload=dict(self.payload,clinic_id='foreign'))])
        result,_=self.call(con)
        self.assertEqual(result['stage'],'binding_and_flags')
        self.assertFalse(any(q.startswith('UPDATE') for q in con.cur.queries))
    def test_closed_window_never_reads_policy(self):
        con=Connection([(True,True,False)])
        result,_=self.call(con)
        self.assertEqual(result['stage'],'connection')
        self.assertFalse(any('FOR UPDATE' in q for q in con.cur.queries))
    def test_ambiguous_commit_is_not_retried(self):
        con=Connection([(True,True,True),self.policy(),(2,self.now+timedelta(hours=2),self.now)],True)
        result,calls=self.call(con)
        self.assertEqual(result['outcome'],'UNKNOWN_RECONCILE_NO_RETRY')
        self.assertEqual(len(calls),1)
        self.assertNotIn('synthetic secret',json.dumps(result))
    def test_success_updates_only_expiry_and_requires_fresh_readback(self):
        expiry=self.now+timedelta(hours=2)
        con=Connection([(True,True,True),self.policy(),(2,expiry,self.now)])
        check=Connection([(2,expiry,True,True,False,False)])
        result,calls=self.call(con,check)
        self.assertEqual(result['outcome'],'RENEWED_AND_READ_BACK')
        self.assertEqual(len(calls),2); self.assertEqual(con.commits,1)
        update=next(q for q in con.cur.queries if q.startswith('UPDATE'))
        assignments=update.split('SET ',1)[1].split(' WHERE ',1)[0]
        self.assertEqual(assignments,"valid_until=clock_timestamp()+interval '2 hours'")
        self.assertTrue(check.cur.queries[0].startswith('SET TRANSACTION READ ONLY'))

if __name__=='__main__': unittest.main()
