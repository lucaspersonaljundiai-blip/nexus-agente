import unittest
from unittest.mock import patch
from nia_postgres_draft_gate import NIABudgetedDraft

class Adapter:
    def __init__(self, fail=False):
        self.calls=0
        self.fail=fail
    def reply(self, message, *, synthetic=False):
        self.calls+=1
        if self.fail: raise RuntimeError("simulated adapter failure")
        return "draft"

class GateTests(unittest.TestCase):
    def setUp(self):
        self.claim_patch=patch("nia_postgres_draft_gate.claim_draft_once")
        self.claim_patch.start()
        self.addCleanup(self.claim_patch.stop)

    def test_reservation_precedes_draft(self):
        adapter=Adapter()
        events=[]
        def reserve(*args,**kwargs):
            events.append("reserved")
            self.assertEqual(adapter.calls,0)
        with patch("nia_postgres_draft_gate.reserve_postgres_atomic",side_effect=reserve):
            gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:None)
            self.assertEqual(gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=True),"draft")
        self.assertEqual(events,["reserved"])
        self.assertEqual(adapter.calls,1)

    def test_failed_reservation_never_calls_adapter(self):
        adapter=Adapter()
        with patch("nia_postgres_draft_gate.reserve_postgres_atomic",side_effect=RuntimeError("blocked")):
            gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:None)
            with self.assertRaises(RuntimeError):
                gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=True)
        self.assertEqual(adapter.calls,0)

    def test_adapter_failure_does_not_refund(self):
        adapter=Adapter(fail=True)
        with patch("nia_postgres_draft_gate.reserve_postgres_atomic") as reserve:
            gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:None)
            with self.assertRaises(RuntimeError):
                gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=True)
            reserve.assert_called_once()

    def test_same_instance_replay_never_calls_adapter_twice(self):
        adapter=Adapter()
        with patch("nia_postgres_draft_gate.reserve_postgres_atomic") as reserve:
            gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:None)
            gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=True)
            with self.assertRaisesRegex(RuntimeError,"Duplicate"):
                gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=True)
            reserve.assert_called_once()
        self.assertEqual(adapter.calls,1)

    def test_real_traffic_rejected(self):
        adapter=Adapter()
        gate=NIABudgetedDraft(adapter=adapter,connection_factory=lambda:None)
        with self.assertRaises(ValueError):
            gate.reply("olá",operation_id="one",reserve_micro_usd=100,synthetic=False)
        self.assertEqual(adapter.calls,0)

if __name__=="__main__": unittest.main()
