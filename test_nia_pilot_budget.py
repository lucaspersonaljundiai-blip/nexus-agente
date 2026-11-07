import os
import sqlite3
from unittest.mock import patch
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from nia_pilot_budget import PilotBudget, BudgetExceeded

class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=os.path.join(self.tmp.name,"budget.sqlite")
        PilotBudget.provision_new(self.path,limit_micro_usd=100)
    def tearDown(self):
        self.tmp.cleanup()
    def test_reservation_survives_reopen(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(70,operation_id="one")
        self.assertEqual(PilotBudget(self.path,limit_micro_usd=100).reserved_micro_usd(),70)
    def test_cap_enforced(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(70,operation_id="one")
        with self.assertRaises(BudgetExceeded): b.reserve(31,operation_id="two")
        self.assertEqual(b.reserved_micro_usd(),70)
    def test_idempotent_replay(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        self.assertEqual(b.reserve(70,operation_id="one"),b.reserve(70,operation_id="one"))
        self.assertEqual(b.reserved_micro_usd(),70)
    def test_conflicting_replay(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(70,operation_id="one")
        with self.assertRaises(ValueError): b.reserve(60,operation_id="one")
    def test_limit_change_rejected(self):
        PilotBudget(self.path,limit_micro_usd=100)
        with self.assertRaises(ValueError): PilotBudget(self.path,limit_micro_usd=200)
    def test_no_memory_ledger(self):
        with self.assertRaises(ValueError): PilotBudget(":memory:")
    def test_invalid_amount(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        with self.assertRaises(ValueError): b.reserve(0)
    def test_concurrent_reservations_cannot_exceed_cap(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        def attempt(i):
            try:
                b.reserve(30,operation_id=f"job-{i}")
                return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted=list(pool.map(attempt,range(12)))
        self.assertEqual(sum(accepted),3)
        self.assertEqual(b.reserved_micro_usd(),90)

    def test_concurrent_replay_is_idempotent(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        def attempt(_):
            return b.reserve(60,operation_id="same")
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(attempt,range(12)))
        self.assertEqual(results,["same"]*12)
        self.assertEqual(b.reserved_micro_usd(),60)

    def test_reopen_after_unfinished_operation_keeps_reservation(self):
        first=PilotBudget(self.path,limit_micro_usd=100)
        first.reserve(80,operation_id="pending-api-call")
        del first
        recovered=PilotBudget(self.path,limit_micro_usd=100)
        self.assertEqual(recovered.reserved_micro_usd(),80)
        with self.assertRaises(BudgetExceeded):
            recovered.reserve(21,operation_id="new-call")
        self.assertEqual(recovered.reserve(80,operation_id="pending-api-call"),"pending-api-call")

    def test_invalid_operation_id_does_not_spend(self):
        budget=PilotBudget(self.path,limit_micro_usd=100)
        with self.assertRaises(ValueError):
            budget.reserve(10,operation_id="x"*129)
        self.assertEqual(budget.reserved_micro_usd(),0)

    def test_pending_inventory_is_read_only(self):
        budget=PilotBudget(self.path,limit_micro_usd=100)
        budget.reserve(60,operation_id="uncertain")
        pending=budget.pending_reservations()
        self.assertEqual(len(pending),1)
        self.assertEqual(pending[0]["operation_id"],"uncertain")
        self.assertEqual(pending[0]["status"],"unreconciled")
        pending.clear()
        self.assertEqual(budget.reserved_micro_usd(),60)

    def test_pending_inventory_survives_reopen(self):
        PilotBudget(self.path,limit_micro_usd=100).reserve(40,operation_id="uncertain")
        recovered=PilotBudget(self.path,limit_micro_usd=100)
        self.assertEqual(recovered.pending_reservations()[0]["reserved_micro_usd"],40)
        self.assertEqual(recovered.reserved_micro_usd(),40)

    def test_confirmed_cost_keeps_full_reservation(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(80,operation_id="one")
        b.confirm_cost("one",25,evidence_ref="synthetic-invoice-1")
        self.assertEqual(b.cost_summary()["confirmed_micro_usd"],25)
        self.assertEqual(b.reserved_micro_usd(),80)
        with self.assertRaises(BudgetExceeded): b.reserve(21,operation_id="two")

    def test_cost_evidence_idempotent_and_immutable(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(60,operation_id="one")
        b.confirm_cost("one",30,evidence_ref="synthetic-1")
        b.confirm_cost("one",30,evidence_ref="synthetic-1")
        with self.assertRaises(ValueError):
            b.confirm_cost("one",31,evidence_ref="synthetic-1")

    def test_cost_above_reservation_rejected(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(60,operation_id="one")
        with self.assertRaises(ValueError):
            b.confirm_cost("one",61,evidence_ref="synthetic-1")
        self.assertEqual(b.cost_summary()["unreconciled_operations"],1)

    def test_unknown_reservation_rejected(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        with self.assertRaises(ValueError):
            b.confirm_cost("missing",0,evidence_ref="synthetic-1")

    def test_confirmed_cost_persists(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(60,operation_id="one")
        b.confirm_cost("one",20,evidence_ref="synthetic-1")
        reopened=PilotBudget(self.path,limit_micro_usd=100)
        self.assertEqual(reopened.cost_summary()["confirmed_micro_usd"],20)
        self.assertEqual(reopened.cost_summary()["unreconciled_operations"],0)

    def test_inventory_distinguishes_recorded_and_unresolved(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(40,operation_id="recorded")
        b.reserve(30,operation_id="unknown")
        b.confirm_cost("recorded",15,evidence_ref="synthetic-receipt")
        inventory={row["operation_id"]:row for row in b.pending_reservations()}
        self.assertEqual(inventory["recorded"]["status"],"cost_recorded")
        self.assertEqual(inventory["recorded"]["recorded_cost_micro_usd"],15)
        self.assertEqual(inventory["unknown"]["status"],"unreconciled")
        self.assertIsNone(inventory["unknown"]["recorded_cost_micro_usd"])
        self.assertEqual(b.cost_summary()["reserved_micro_usd"],70)
        self.assertEqual(b.cost_summary()["unreconciled_operations"],1)

    def test_concurrent_confirmation_is_idempotent(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(80,operation_id="one")
        def confirm(_):
            b.confirm_cost("one",25,evidence_ref="synthetic-evidence")
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(confirm,range(12)))
        self.assertEqual(b.cost_summary()["confirmed_micro_usd"],25)
        self.assertEqual(b.reserved_micro_usd(),80)

    def test_conflicting_concurrent_confirmations_do_not_overwrite(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(80,operation_id="one")
        def confirm(amount):
            try:
                b.confirm_cost("one",amount,evidence_ref=f"synthetic-{amount}")
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(confirm,[20,30]))
        self.assertEqual(sum(results),1)
        self.assertIn(b.cost_summary()["confirmed_micro_usd"],(20,30))
        self.assertEqual(b.reserved_micro_usd(),80)

    def test_missing_ledger_never_recreated(self):
        os.unlink(self.path)
        with self.assertRaises(FileNotFoundError):
            PilotBudget(self.path,limit_micro_usd=100)
        self.assertFalse(os.path.exists(self.path))

    def test_missing_ledger_blocks_reserve(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        os.unlink(self.path)
        with self.assertRaises(FileNotFoundError):
            b.reserve(10,operation_id="after-loss")
        self.assertFalse(os.path.exists(self.path))

    def test_explicit_provision_refuses_existing_file(self):
        with self.assertRaises(FileExistsError):
            PilotBudget.provision_new(self.path,limit_micro_usd=100)

    def test_corrupted_ledger_fails_closed(self):
        with open(self.path,"wb") as stream:
            stream.write(b"not a sqlite database")
        with self.assertRaises((ValueError,sqlite3.DatabaseError)):
            PilotBudget(self.path,limit_micro_usd=100)

    def test_missing_required_table_fails_closed(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE confirmed_costs")
        with self.assertRaisesRegex(ValueError,"schema missing"):
            PilotBudget(self.path,limit_micro_usd=100)

    def test_file_replacement_blocks_existing_instance(self):
        budget=PilotBudget(self.path,limit_micro_usd=100)
        old=self.path+".old"
        os.rename(self.path,old)
        PilotBudget.provision_new(self.path,limit_micro_usd=100)
        with self.assertRaisesRegex(RuntimeError,"replaced"):
            budget.reserve(10,operation_id="after-replace")

    def test_symlink_ledger_rejected(self):
        target=self.path+".real"
        os.rename(self.path,target)
        os.symlink(target,self.path)
        with self.assertRaises(ValueError):
            PilotBudget(self.path,limit_micro_usd=100)

    def test_path_swap_during_connect_fails_closed(self):
        budget=PilotBudget(self.path,limit_micro_usd=100)
        real_connect=sqlite3.connect
        swapped=[False]
        def swapping_connect(*args,**kwargs):
            connection=real_connect(*args,**kwargs)
            if not swapped[0]:
                swapped[0]=True
                os.rename(self.path,self.path+".old")
                with real_connect(self.path) as replacement:
                    replacement.execute("CREATE TABLE budget_config (id INTEGER PRIMARY KEY, limit_micro INTEGER NOT NULL)")
                    replacement.execute("INSERT INTO budget_config VALUES (1,100)")
            return connection
        with patch("nia_pilot_budget.sqlite3.connect",side_effect=swapping_connect):
            with self.assertRaisesRegex(RuntimeError,"changed during connect"):
                budget.reserve(10,operation_id="swap")
        self.assertTrue(swapped[0])

    def test_over_limit_persisted_ledger_rejected(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(80,operation_id="one")
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO reservations VALUES ('tampered', 30, 0)")
        with self.assertRaisesRegex(ValueError,"over limit"):
            PilotBudget(self.path,limit_micro_usd=100)

    def test_cost_evidence_above_reservation_rejected_on_reopen(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(50,operation_id="one")
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO confirmed_costs VALUES ('one', 60, 'tampered', 0)")
        with self.assertRaisesRegex(ValueError,"inconsistent"):
            PilotBudget(self.path,limit_micro_usd=100)

    def test_exact_limit(self):
        b=PilotBudget(self.path,limit_micro_usd=100)
        b.reserve(100,operation_id="one")
        self.assertEqual(b.reserved_micro_usd(),100)
        with self.assertRaises(BudgetExceeded): b.reserve(1,operation_id="two")
if __name__=="__main__": unittest.main()
