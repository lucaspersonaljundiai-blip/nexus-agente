"""Disposable PostgreSQL integration test. Never use operational credentials.

Requires NIA_TEST_POSTGRES_DSN and a disposable database. The CI service
creates a fresh postgres container for this job. All test tables are temporary
to the isolated database, not a production migration.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from nia_postgres_draft_gate import NIABudgetedDraft
from nia_postgres_budget_contract import claim_draft_once, record_verified_cost, budget_reconciliation_report, list_unreconciled_operations, audit_budget_integrity
from nia_postgres_budget_contract import SCHEMA, reserve_postgres, inspect_reservation, reconcile_commit_outcome, reserve_postgres_atomic, CommitOutcomeUnknown, BudgetExceeded

DSN = os.environ.get("NIA_TEST_POSTGRES_DSN")
try:
    import psycopg
except ImportError:
    psycopg = None

@unittest.skipUnless(DSN and psycopg, "Requires isolated PostgreSQL and psycopg")
class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN or psycopg is None:
            return
        with psycopg.connect(DSN) as db:
            with db.cursor() as cur:
                for table in ("nia_budget_confirmations","nia_budget_dispatches","nia_budget_reservations","nia_budget_config"):
                    cur.execute("DROP TABLE IF EXISTS " + table)
                cur.execute(SCHEMA)
                cur.execute("INSERT INTO nia_budget_config (id,limit_micro) VALUES (1,100)")

    def setUp(self):
        with psycopg.connect(DSN) as db:
            db.execute("DELETE FROM nia_budget_confirmations")
            db.execute("DELETE FROM nia_budget_dispatches")
            db.execute("DELETE FROM nia_budget_reservations")

    def _reserve(self, operation_id, amount):
        with psycopg.connect(DSN) as db:
            return reserve_postgres(db, operation_id=operation_id,
                                    amount_micro_usd=amount,limit_micro_usd=100)

    def test_concurrent_reservations_capped(self):
        def attempt(i):
            try:
                self._reserve("concurrent-"+str(i),30)
                return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted=list(pool.map(attempt,range(12)))
        self.assertEqual(sum(accepted),3)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT SUM(amount_micro) FROM nia_budget_reservations").fetchone()[0],90)

    def test_duplicate_operation_replay(self):
        def attempt(_):
            return self._reserve("same-operation",60)
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(attempt,range(10))),["same-operation"]*10)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_reservations").fetchone()[0],1)

    def test_uncommitted_reservation_rolls_back_after_disconnect(self):
        connection=psycopg.connect(DSN)
        try:
            reserve_postgres(connection,operation_id="interrupted",amount_micro_usd=80,limit_micro_usd=100)
            # Simulate worker ending before COMMIT: closing transaction rolls it back.
        finally:
            connection.close()
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_reservations WHERE operation_id='interrupted'"
            ).fetchone()[0],0)
        self.assertEqual(self._reserve("recovered",80),"recovered")

    def test_committed_reservation_survives_reconnect(self):
        self.assertEqual(self._reserve("durable",80),"durable")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT amount_micro FROM nia_budget_reservations WHERE operation_id='durable'"
            ).fetchone()[0],80)
        with self.assertRaises(BudgetExceeded):
            self._reserve("over-cap-after-reconnect",21)

    def test_uncertain_ack_reconciles_before_retry(self):
        # Simulate a commit that succeeded but whose acknowledgement was lost.
        self.assertEqual(self._reserve("ack-lost",70),"ack-lost")
        with psycopg.connect(DSN) as db:
            recorded=db.execute(
                "SELECT amount_micro FROM nia_budget_reservations WHERE operation_id=%s",
                ("ack-lost",)
            ).fetchone()
        self.assertEqual(recorded,(70,))
        self.assertEqual(self._reserve("ack-lost",70),"ack-lost")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_reservations WHERE operation_id=%s",
                ("ack-lost",)
            ).fetchone()[0],1)
        with self.assertRaises(BudgetExceeded):
            self._reserve("separate-request",31)

    def test_read_only_reconciliation_on_fresh_connection(self):
        self.assertEqual(inspect_reservation(lambda:psycopg.connect(DSN),operation_id="not-there"),None)
        self._reserve("committed",55)
        self.assertEqual(inspect_reservation(lambda:psycopg.connect(DSN),operation_id="committed"),55)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_reservations").fetchone()[0],1)

    def test_commit_succeeds_but_ack_lost(self):
        class LostAckConnection:
            def __init__(self, real):
                self.real=real
                self.autocommit=real.autocommit
            def cursor(self): return self.real.cursor()
            def commit(self):
                self.real.commit()
                raise ConnectionError("simulated lost COMMIT acknowledgement")
            def rollback(self): return self.real.rollback()
            def close(self): return self.real.close()
        with self.assertRaises(CommitOutcomeUnknown):
            reserve_postgres_atomic(
                lambda: LostAckConnection(psycopg.connect(DSN)),
                operation_id="lost-ack",amount_micro_usd=70,limit_micro_usd=100)
        self.assertEqual(reconcile_commit_outcome(
            lambda:psycopg.connect(DSN),operation_id="lost-ack",
            amount_micro_usd=70),"committed")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_reservations WHERE operation_id='lost-ack'"
            ).fetchone()[0],1)
        with self.assertRaises(BudgetExceeded):
            self._reserve("would-exceed",31)

    def test_draft_gate_real_database_reserves_first(self):
        class Adapter:
            def __init__(self): self.calls=0
            def reply(self,message,*,synthetic=False):
                self.calls+=1
                return "rascunho"
        adapter=Adapter()
        gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:psycopg.connect(DSN),
                              limit_micro_usd=100)
        self.assertEqual(gate.reply("olá",operation_id="draft-1",
                                    reserve_micro_usd=70,synthetic=True),"rascunho")
        self.assertEqual(adapter.calls,1)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT amount_micro FROM nia_budget_reservations WHERE operation_id='draft-1'"
            ).fetchone()[0],70)
        with self.assertRaises(BudgetExceeded):
            gate.reply("outra",operation_id="draft-2",reserve_micro_usd=31,synthetic=True)
        self.assertEqual(adapter.calls,1)

    def test_durable_claim_survives_new_instance(self):
        self._reserve("single-use",50)
        self.assertEqual(claim_draft_once(lambda:psycopg.connect(DSN),
                                          operation_id="single-use"),"single-use")
        with self.assertRaises(RuntimeError):
            claim_draft_once(lambda:psycopg.connect(DSN),operation_id="single-use")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_dispatches WHERE operation_id='single-use'"
            ).fetchone()[0],1)

    def test_concurrent_dispatch_claim_only_one_wins(self):
        self._reserve("parallel-claim",50)
        def attempt(_):
            try:
                claim_draft_once(lambda:psycopg.connect(DSN),operation_id="parallel-claim")
                return True
            except RuntimeError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(attempt,range(12)))
        self.assertEqual(sum(results),1)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_dispatches WHERE operation_id='parallel-claim'"
            ).fetchone()[0],1)

    def test_missing_reservation_cannot_claim_dispatch(self):
        with self.assertRaises(RuntimeError):
            claim_draft_once(lambda:psycopg.connect(DSN),operation_id="not-reserved")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_dispatches").fetchone()[0],0)

    def test_dispatch_claim_commit_ack_lost_does_not_allow_second_claim(self):
        class LostAckConnection:
            def __init__(self, real):
                self.real=real
                self.autocommit=real.autocommit
            def cursor(self): return self.real.cursor()
            def commit(self):
                self.real.commit()
                raise ConnectionError("lost claim acknowledgement")
            def rollback(self): return self.real.rollback()
            def close(self): return self.real.close()
        self._reserve("claim-ack-lost",50)
        with self.assertRaises(CommitOutcomeUnknown):
            claim_draft_once(lambda:LostAckConnection(psycopg.connect(DSN)),
                             operation_id="claim-ack-lost")
        with self.assertRaises(RuntimeError):
            claim_draft_once(lambda:psycopg.connect(DSN),
                             operation_id="claim-ack-lost")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_dispatches WHERE operation_id='claim-ack-lost'"
            ).fetchone()[0],1)

    def test_verified_cost_evidence_is_idempotent_and_never_refunds(self):
        self._reserve("cost-1",80)
        factory=lambda:psycopg.connect(DSN)
        self.assertEqual(record_verified_cost(factory,operation_id="cost-1",
                         amount_micro_usd=35,evidence_ref="manual-billing-check"),"cost-1")
        self.assertEqual(record_verified_cost(factory,operation_id="cost-1",
                         amount_micro_usd=35,evidence_ref="manual-billing-check"),"cost-1")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_confirmations WHERE operation_id='cost-1'"
            ).fetchone()[0],1)
            self.assertEqual(db.execute(
                "SELECT amount_micro FROM nia_budget_reservations WHERE operation_id='cost-1'"
            ).fetchone()[0],80)
        with self.assertRaises(BudgetExceeded):
            self._reserve("cost-2",21)

    def test_cost_over_reservation_rejected(self):
        self._reserve("cost-over",50)
        with self.assertRaises(ValueError):
            record_verified_cost(lambda:psycopg.connect(DSN),operation_id="cost-over",
                                 amount_micro_usd=51,evidence_ref="manual-billing-check")
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_confirmations").fetchone()[0],0)

    def test_global_reconciliation_report_keeps_reserved_budget(self):
        self._reserve("report-a",60)
        self._reserve("report-b",20)
        record_verified_cost(lambda:psycopg.connect(DSN),operation_id="report-a",
                             amount_micro_usd=15,evidence_ref="manual-billing-check")
        report=budget_reconciliation_report(lambda:psycopg.connect(DSN),limit_micro_usd=100)
        self.assertEqual(report["reserved_micro_usd"],80)
        self.assertEqual(report["confirmed_micro_usd"],15)
        self.assertEqual(report["unreconciled_operations"],1)
        self.assertEqual(report["remaining_capacity_micro_usd"],20)
        self.assertFalse(report["provider_billing_verified"])

    def test_unreconciled_queue_excludes_verified_costs(self):
        self._reserve("pending-one",30)
        self._reserve("verified-one",40)
        record_verified_cost(lambda:psycopg.connect(DSN),operation_id="verified-one",
                             amount_micro_usd=15,evidence_ref="manual-billing-check")
        rows=list_unreconciled_operations(lambda:psycopg.connect(DSN))
        self.assertEqual(rows,[{"operation_id":"pending-one","reserved_micro_usd":30}])

    def test_integrity_audit_valid_and_over_budget(self):
        self._reserve("audit-one",70)
        self.assertEqual(audit_budget_integrity(lambda:psycopg.connect(DSN),
                         limit_micro_usd=100)["remaining_capacity_micro_usd"],30)
        with psycopg.connect(DSN) as db:
            db.execute("INSERT INTO nia_budget_reservations (operation_id,amount_micro) VALUES ('tampered',40)")
        with self.assertRaisesRegex(ValueError,"integrity failed"):
            audit_budget_integrity(lambda:psycopg.connect(DSN),limit_micro_usd=100)

    def test_integrity_audit_rejects_cost_above_reservation(self):
        self._reserve("audit-cost",40)
        with psycopg.connect(DSN) as db:
            db.execute(
                "INSERT INTO nia_budget_confirmations (operation_id,amount_micro,evidence_ref) "
                "VALUES ('audit-cost',41,'tampered')"
            )
        with self.assertRaisesRegex(ValueError,"integrity failed"):
            audit_budget_integrity(lambda:psycopg.connect(DSN),limit_micro_usd=100)

    def test_two_draft_instances_never_dispatch_same_operation_twice(self):
        from threading import Lock
        class Adapter:
            def __init__(self):
                self.calls=0
                self.lock=Lock()
            def reply(self,message,*,synthetic=False):
                with self.lock:
                    self.calls+=1
                return "rascunho"
        adapter=Adapter()
        def attempt(_):
            gate=NIABudgetedDraft(adapter=adapter,
                connection_factory=lambda:psycopg.connect(DSN),
                limit_micro_usd=100)
            try:
                return gate.reply("olá",operation_id="shared-operation",
                                  reserve_micro_usd=60,synthetic=True)
            except RuntimeError:
                return "blocked"
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(attempt,range(10)))
        self.assertEqual(results.count("rascunho"),1)
        self.assertEqual(results.count("blocked"),9)
        self.assertEqual(adapter.calls,1)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_reservations WHERE operation_id='shared-operation'"
            ).fetchone()[0],1)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM nia_budget_dispatches WHERE operation_id='shared-operation'"
            ).fetchone()[0],1)

    def test_failed_transaction_rolls_back(self):
        with self.assertRaises(BudgetExceeded):
            self._reserve("too-large",101)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_reservations").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
