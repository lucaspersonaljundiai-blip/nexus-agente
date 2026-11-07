import unittest
from nia_postgres_budget_contract import reserve_postgres, reserve_postgres_atomic, inspect_reservation, reconcile_commit_outcome, CommitOutcomeUnknown, BudgetExceeded

class Cursor:
    def __init__(self, rows):
        self.rows=iter(rows); self.calls=[]
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql,params=None): self.calls.append((sql,params))
    def fetchone(self): return next(self.rows)

class Connection:
    autocommit=False
    def __init__(self,rows): self.cur=Cursor(rows)
    def cursor(self): return self.cur

class ContractTests(unittest.TestCase):
    def test_reserves_with_locked_global_config(self):
        db=Connection([(100,),None,(40,)])
        self.assertEqual(reserve_postgres(db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100),"one")
        self.assertIn("FOR UPDATE",db.cur.calls[0][0])
        self.assertIn("INSERT INTO",db.cur.calls[-1][0])
    def test_over_budget_rejected_without_insert(self):
        db=Connection([(100,),None,(80,)])
        with self.assertRaises(BudgetExceeded):
            reserve_postgres(db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100)
        self.assertFalse(any("INSERT INTO" in sql for sql,_ in db.cur.calls))
    def test_idempotent_replay(self):
        db=Connection([(100,),(30,)])
        self.assertEqual(reserve_postgres(db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100),"one")
        self.assertFalse(any("INSERT INTO" in sql for sql,_ in db.cur.calls))
    def test_config_missing(self):
        db=Connection([None])
        with self.assertRaises(ValueError):
            reserve_postgres(db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100)
    def test_atomic_wrapper_commits_and_closes(self):
        db=Connection([(100,),None,(40,)])
        db.commit=lambda: setattr(db,"committed",True)
        db.rollback=lambda: setattr(db,"rolled_back",True)
        db.close=lambda: setattr(db,"closed",True)
        self.assertEqual(reserve_postgres_atomic(lambda:db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100),"one")
        self.assertTrue(db.committed)
        self.assertTrue(db.closed)

    def test_atomic_wrapper_rolls_back_and_closes(self):
        db=Connection([(100,),None,(90,)])
        db.commit=lambda: setattr(db,"committed",True)
        db.rollback=lambda: setattr(db,"rolled_back",True)
        db.close=lambda: setattr(db,"closed",True)
        with self.assertRaises(BudgetExceeded):
            reserve_postgres_atomic(lambda:db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100)
        self.assertTrue(db.rolled_back)
        self.assertTrue(db.closed)
        self.assertFalse(hasattr(db,"committed"))

    def test_ambiguous_commit_never_auto_retries(self):
        db=Connection([(100,),None,(40,)])
        db.commit=lambda: (_ for _ in ()).throw(ConnectionError("lost ack"))
        db.rollback=lambda: setattr(db,"rolled_back",True)
        db.close=lambda: setattr(db,"closed",True)
        with self.assertRaises(CommitOutcomeUnknown):
            reserve_postgres_atomic(lambda:db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100)
        self.assertTrue(db.closed)
        self.assertFalse(hasattr(db,"rolled_back"))
        self.assertEqual(sum("INSERT INTO" in sql for sql,_ in db.cur.calls),1)

    def test_reconciliation_reads_without_writing(self):
        db=Connection([(30,)])
        db.rollback=lambda: setattr(db,"rolled_back",True)
        db.close=lambda: setattr(db,"closed",True)
        self.assertEqual(inspect_reservation(lambda:db,operation_id="one"),30)
        self.assertTrue(db.closed)
        self.assertTrue(db.rolled_back)
        self.assertFalse(any("INSERT" in sql for sql,_ in db.cur.calls))

    def test_reconcile_commit_outcome_three_states(self):
        for row, expected in [((30,), "committed"), (None, "absent"), ((40,), "conflict")]:
            db=Connection([row])
            db.rollback=lambda:None
            db.close=lambda:None
            self.assertEqual(reconcile_commit_outcome(lambda db=db:db,
                operation_id="one",amount_micro_usd=30),expected)

    def test_autocommit_forbidden(self):
        db=Connection([])
        db.autocommit=True
        with self.assertRaises(ValueError):
            reserve_postgres(db,operation_id="one",amount_micro_usd=30,limit_micro_usd=100)
if __name__=="__main__": unittest.main()
