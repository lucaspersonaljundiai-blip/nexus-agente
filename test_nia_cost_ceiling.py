import unittest
from unittest.mock import patch
from nia_cost_ceiling import worst_case_micro_usd
from nia_postgres_draft_gate import NIABudgetedDraft
from nia_approved_rate_policy import ApprovedRatePolicy

class CeilingTests(unittest.TestCase):
    def test_rounds_up(self):
        self.assertEqual(worst_case_micro_usd(
            max_input_tokens=1,max_output_tokens=1,
            input_rate_micro_per_million=1,output_rate_micro_per_million=1),1)
    def test_exact_integer_ceiling(self):
        self.assertEqual(worst_case_micro_usd(
            max_input_tokens=1000,max_output_tokens=250,
            input_rate_micro_per_million=1_000_000,
            output_rate_micro_per_million=4_000_000),2000)
    def test_invalid_rates_fail_closed(self):
        for value in (0,-1,1.5,True,None):
            with self.assertRaises(ValueError):
                worst_case_micro_usd(max_input_tokens=100,max_output_tokens=250,
                    input_rate_micro_per_million=value,output_rate_micro_per_million=4_000_000)
    def test_ceiling_reserved_before_draft(self):
        class Adapter:
            model="gpt-4.1-mini"
            def reply(self,*args,**kwargs): return "draft"
        policy=ApprovedRatePolicy(model="gpt-4.1-mini",version="reviewed-test-only",
            max_input_tokens=1000,max_output_tokens=250,
            input_rate_micro_per_million=1_000_000,
            output_rate_micro_per_million=4_000_000)
        with patch("nia_postgres_draft_gate.reserve_postgres_atomic") as reserve, patch(
                "nia_postgres_draft_gate.claim_draft_once"):
            gate=NIABudgetedDraft(adapter=Adapter(),connection_factory=lambda:None)
            result=gate.reply_with_policy("olá",operation_id="test",synthetic=True,
                policy=policy,max_input_tokens=1000,max_output_tokens=250)
            self.assertEqual(result,"draft")
            self.assertEqual(reserve.call_args.kwargs["amount_micro_usd"],2000)

    def test_output_ceiling_must_match_actual_adapter(self):
        class Adapter:
            model="gpt-4.1-mini"
            def reply(self,*args,**kwargs): return "draft"
        policy=ApprovedRatePolicy(model="gpt-4.1-mini",version="test",
            max_input_tokens=1000,max_output_tokens=500,
            input_rate_micro_per_million=1_000_000,
            output_rate_micro_per_million=4_000_000)
        gate=NIABudgetedDraft(adapter=Adapter(),connection_factory=lambda:None)
        with self.assertRaisesRegex(ValueError,"match adapter"):
            gate.reply_with_policy("olá",operation_id="test",synthetic=True,
                policy=policy,max_input_tokens=1000,max_output_tokens=100)

    def test_input_ceiling_rejects_underestimated_message(self):
        class Adapter:
            model="gpt-4.1-mini"
            def reply(self,*args,**kwargs): return "draft"
        policy=ApprovedRatePolicy(model="gpt-4.1-mini",version="test",
            max_input_tokens=1000,max_output_tokens=250,
            input_rate_micro_per_million=1_000_000,
            output_rate_micro_per_million=4_000_000)
        gate=NIABudgetedDraft(adapter=Adapter(),connection_factory=lambda:None)
        with self.assertRaisesRegex(ValueError,"UTF-8 bound"):
            gate.reply_with_policy("Mensagem com acentuação çã",operation_id="test",
                synthetic=True,policy=policy,max_input_tokens=1,max_output_tokens=250)

    def test_model_mismatch_rejected(self):
        class Adapter:
            model="other"
            def reply(self,*args,**kwargs): return "draft"
        policy=ApprovedRatePolicy(model="gpt-4.1-mini",version="test",
            max_input_tokens=1000,max_output_tokens=250,
            input_rate_micro_per_million=1_000_000,
            output_rate_micro_per_million=4_000_000)
        gate=NIABudgetedDraft(adapter=Adapter(),connection_factory=lambda:None)
        with self.assertRaises(ValueError):
            gate.reply_with_policy("olá",operation_id="test",synthetic=True,
                policy=policy,max_input_tokens=1000,max_output_tokens=250)

if __name__=="__main__": unittest.main()
