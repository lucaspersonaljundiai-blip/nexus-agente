import json
import unittest
from unittest.mock import Mock, patch
from nia_fixed_pilot_fixture import FIXED_PILOT_INPUT
from nia_openai_adapter import DEFAULT_INSTRUCTIONS
from nia_one_shot_transport import OneShotResponsesTransport
from nia_paid_transport_assembly import FixedFixtureDraftGate, build_one_shot_review_candidate


def payload(text=FIXED_PILOT_INPUT):
    return dict(model='gpt-4.1-mini', instructions=DEFAULT_INSTRUCTIONS,
                input=text, store=False, max_output_tokens=250)


class FixedPilotTests(unittest.TestCase):
    def test_arbitrary_input_rejected_before_secret_or_http(self):
        for text in ('arbitrary text', 'FICTITIOUS_PRIVATE_DATA', FIXED_PILOT_INPUT + ' '):
            with self.subTest(text=text), patch('nia_one_shot_transport.os.environ.get') as secret, patch('nia_one_shot_transport.urlopen') as network:
                with self.assertRaises(ValueError):
                    OneShotResponsesTransport(explicitly_authorized=True)(payload(text))
                secret.assert_not_called()
                network.assert_not_called()

    def test_exact_fixture_uses_mock_http_only(self):
        response=Mock(status=200)
        response.read.return_value=b'{"status":"completed"}'
        context=Mock()
        context.__enter__=Mock(return_value=response)
        context.__exit__=Mock(return_value=False)
        with patch('nia_one_shot_transport.os.environ.get', return_value='sk-offline-fixture-not-a-key'), patch('nia_one_shot_transport.urlopen', return_value=context) as network:
            transport=OneShotResponsesTransport(explicitly_authorized=True)
            self.assertEqual(transport(payload()), {'status':'completed'})
            request=network.call_args.args[0]
            self.assertEqual(json.loads(request.data)['input'], FIXED_PILOT_INPUT)
            with self.assertRaises(RuntimeError): transport(payload())
            network.assert_called_once()

    def test_uncertain_result_never_retries(self):
        with patch('nia_one_shot_transport.os.environ.get', return_value='sk-offline-fixture-not-a-key'), patch('nia_one_shot_transport.urlopen', side_effect=TimeoutError) as network:
            transport=OneShotResponsesTransport(explicitly_authorized=True)
            for _ in range(2):
                with self.assertRaises(RuntimeError): transport(payload())
            network.assert_called_once()

    def test_false_synthetic_claim_rejected_before_reservation(self):
        adapter=Mock()
        with patch('nia_postgres_draft_gate.reserve_postgres_atomic') as reserve, patch('nia_postgres_draft_gate.claim_draft_once') as claim:
            gate=FixedFixtureDraftGate(adapter=adapter, connection_factory=lambda:None)
            for text in ('arbitrary text', 'FICTITIOUS_PRIVATE_DATA'):
                with self.assertRaises(ValueError):
                    gate.reply(text, operation_id='fake', reserve_micro_usd=100, synthetic=True)
            reserve.assert_not_called(); claim.assert_not_called(); adapter.reply.assert_not_called()

    def test_fixed_entrypoint_reserve_then_claim_then_draft(self):
        events=[]
        adapter=Mock()
        adapter.reply.side_effect=lambda text, **kw: events.append(('draft',text)) or 'draft'
        with patch('nia_postgres_draft_gate.reserve_postgres_atomic', side_effect=lambda *a,**k:events.append('reserve')), patch('nia_postgres_draft_gate.claim_draft_once', side_effect=lambda *a,**k:events.append('claim')):
            gate=FixedFixtureDraftGate(adapter=adapter, connection_factory=lambda:None)
            self.assertEqual(gate.reply_fixed_fixture(operation_id='one',reserve_micro_usd=100),'draft')
            with self.assertRaises(RuntimeError):
                gate.reply_fixed_fixture(operation_id='one',reserve_micro_usd=100)
        self.assertEqual(events,['reserve','claim',('draft',FIXED_PILOT_INPUT)])

    def test_policy_path_cannot_bypass_fixed_gate(self):
        from nia_approved_rate_policy import official_gpt41_mini_text_policy
        adapter=Mock(model='gpt-4.1-mini')
        with patch('nia_postgres_draft_gate.reserve_postgres_atomic') as reserve:
            gate=FixedFixtureDraftGate(adapter=adapter, connection_factory=lambda:None)
            with self.assertRaises(ValueError):
                gate.reply_with_policy('arbitrary text',operation_id='policy',policy=official_gpt41_mini_text_policy(),synthetic=True,max_input_tokens=4000,max_output_tokens=250)
            reserve.assert_not_called(); adapter.reply.assert_not_called()

    def test_review_candidate_uses_fixed_gate_without_network(self):
        with patch.dict('os.environ', {'NIA_PAID_PILOT_ENV':'isolated-approved-test'}), patch('nia_one_shot_transport.urlopen') as network:
            gate,_=build_one_shot_review_candidate(connection_factory=lambda:None,technical_approval=True)
            self.assertIsInstance(gate,FixedFixtureDraftGate)
            network.assert_not_called()

if __name__=='__main__': unittest.main()
