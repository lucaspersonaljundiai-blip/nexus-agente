"""Pure synthetic receipts; no Meta, Calendar, Postgres, Render or PII."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import STAGES, inspect, main

RUN = 'synthetic-run-only'
SHA = 'a' * 40


def fixture(*, exam_choice='2', exam_kind=False, kind_choice='1'):
    selected = [s for s in STAGES if (exam_kind or not s.startswith('exam_kind_'))]
    events = []
    for i, stage in enumerate(selected):
        event = {'stage': stage, 'run_id': RUN, 'source_sha': SHA,
                 'occurred_at_utc': f'2026-11-17T19:{i:02d}:00Z', 'outcome': 'observed'}
        if stage.endswith('_audio') or stage in ('presentation_image', 'patient_confirmation', 'closing'):
            event['delivery_status'] = 'delivered'
        if stage == 'motive_answer':
            event['choice'] = '1'
        if stage == 'visit_answer':
            event['choice'] = '2'
        if stage == 'selection':
            event['choice'] = 'slot-a'
        if stage == 'confirmation':
            event['choice'] = 'confirmar'
        if stage == 'exams_answer':
            if exam_choice is not None:
                event['choice'] = exam_choice
        if stage == 'exam_kind_answer' and kind_choice is not None:
            event['choice'] = kind_choice
        events.append(event)
    return {'run_id': RUN, 'source_sha': SHA, 'environment': 'TEST', 'events': events}


class ExamChoiceRegression(unittest.TestCase):
    def test_complete_fixture_keeps_delivered_closing(self):
        rows = fixture()['events']
        closing = next(row for row in rows if row['stage'] == 'closing')
        self.assertEqual(closing['delivery_status'], 'delivered')

    def test_no_choice_must_not_be_green(self):
        result = inspect(fixture(exam_choice=None))
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('exams_choice_missing_or_invalid', result['missing_evidence'])

    def test_sim_requires_conditional_question(self):
        result = inspect(fixture(exam_choice='Sim'))
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('conditional_question_evidence_missing', result['missing_evidence'])

    def test_conditional_answer_without_choice_is_incomplete(self):
        result = inspect(fixture(exam_choice='1', exam_kind=True, kind_choice=None))
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('exam_kind_choice_missing_or_invalid', result['missing_evidence'])

    def test_explicit_no_with_no_conditional_is_valid(self):
        result = inspect(fixture(exam_choice='2'))
        self.assertEqual(result['classification'], 'NO_CONTRADICTION_ON_DECLARED_FIELDS')
        self.assertFalse(result['v7_homologated'])

    def test_sim_with_valid_conditional_is_valid(self):
        result = inspect(fixture(exam_choice='sim', exam_kind=True, kind_choice='1'))
        self.assertEqual(result['classification'], 'NO_CONTRADICTION_ON_DECLARED_FIELDS')
        self.assertFalse(result['v7_homologated'])

    def test_selection_without_explicit_choice_is_incomplete(self):
        data = fixture()
        next(e for e in data['events'] if e['stage'] == 'selection').pop('choice')
        result = inspect(data)
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('selection_choice_missing_or_invalid', result['missing_evidence'])

    def test_confirmation_without_explicit_choice_is_incomplete(self):
        data = fixture()
        next(e for e in data['events'] if e['stage'] == 'confirmation').pop('choice')
        result = inspect(data)
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('confirmation_choice_missing_or_invalid', result['missing_evidence'])

    def test_negative_confirmation_is_not_second_click(self):
        data = fixture()
        next(e for e in data['events'] if e['stage'] == 'confirmation')['choice'] = 'não'
        result = inspect(data)
        self.assertEqual(result['classification'], 'INCOMPLETE')
        self.assertIn('confirmation_choice_missing_or_invalid', result['missing_evidence'])

    def test_invalid_nested_choice_cli_nonzero_without_echo(self):
        data = fixture(exam_choice={'patient': 'DO_NOT_ECHO'})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'receipt.json'
            path.write_text(json.dumps(data), encoding='utf-8')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(path)])
            self.assertEqual(status, 1)
            self.assertNotIn('DO_NOT_ECHO', out.getvalue())


if __name__ == '__main__':
    unittest.main()
