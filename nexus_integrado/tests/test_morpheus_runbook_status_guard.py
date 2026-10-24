"""Independent regression: the form's status column must be checked."""
import unittest
import test_trinity_witness_runbook_contract as contract


class FormStatusGuardTests(unittest.TestCase):
    def guard(self, document):
        case = contract.TrinityWitnessRunbookContractTests(
            'test_report_form_exactly_ten_pending_gates')
        case.document = document
        case.test_report_form_exactly_ten_pending_gates()

    def test_complete_published_form_is_pending(self):
        self.guard(contract.RUNBOOK.read_text(encoding='utf-8'))

    def test_every_promoted_status_is_rejected_even_when_last_column_pending(self):
        original = contract.RUNBOOK.read_text(encoding='utf-8')
        for number in range(1, 11):
            with self.subTest(gate=number):
                needle = f'| G{number:02d} | PENDENTE |'
                self.assertEqual(original.count(needle), 1)
                mutated = original.replace(needle, f'| G{number:02d} | PASSOU |', 1)
                with self.assertRaises(AssertionError):
                    self.guard(mutated)


if __name__ == '__main__':
    unittest.main()
