import unittest

from scripts.v6_intake_sequence import Intake, pending, acknowledge, answer, stop


class IntakeSequenceTest(unittest.TestCase):
    def sent(self, state):
        return acknowledge(state, revision=state.revision, outcome='accepted')

    def begin(self):
        state = Intake()
        self.assertEqual(pending(state).kind, 'welcome_image')
        state = self.sent(state)
        self.assertEqual(pending(state).kind, 'welcome_audio')
        state = self.sent(state)
        self.assertEqual(state.stage, 'motive')
        return state

    def reply(self, state, choice):
        state = self.sent(state)
        self.assertIsNone(pending(state))
        return answer(state, revision=state.revision, choice=choice)

    def test_complete_no_exams_order(self):
        state = self.begin()
        for stage, choice in [('motive', '2'), ('visit', '1'), ('exams', '2')]:
            self.assertEqual(state.stage, stage)
            self.assertFalse(state.ready_for_availability)
            state = self.reply(state, choice)
        self.assertTrue(state.ready_for_availability)
        self.assertEqual(dict(state.answers), {
            'motive': 'limpeza_ficticia', 'visit': 'primeira_consulta', 'exams': 'nao'})
        self.assertIsNone(pending(state))

    def test_exams_branch_waits_for_kind(self):
        state = self.begin()
        for choice in ['1', '2', '1']:
            state = self.reply(state, choice)
        self.assertEqual(state.stage, 'exam_kind')
        self.assertFalse(state.ready_for_availability)
        state = self.reply(state, '2')
        self.assertTrue(state.ready_for_availability)
        self.assertEqual(dict(state.answers)['exam_kind'], 'tomografia_ficticia')

    def test_do_not_know_exams_skips_kind(self):
        state = self.begin()
        for choice in ['3', '2', '3']:
            state = self.reply(state, choice)
        self.assertTrue(state.ready_for_availability)
        self.assertNotIn('exam_kind', dict(state.answers))

    def test_no_response_before_prompt_receipt(self):
        state = self.begin()
        self.assertEqual(answer(state, revision=state.revision, choice='1'), state)

    def test_old_response_does_not_answer_next_question(self):
        state = self.sent(self.begin())
        old_revision = state.revision
        state = answer(state, revision=old_revision, choice='1')
        state = self.sent(state)
        self.assertEqual(answer(state, revision=old_revision, choice='1'), state)

    def test_replayed_receipt_does_not_skip_audio(self):
        state = self.sent(Intake())
        self.assertEqual(acknowledge(state, revision=0, outcome='accepted'), state)
        self.assertEqual(pending(state).kind, 'welcome_audio')

    def test_unknown_or_rejected_send_holds_without_retry(self):
        for outcome in ['unknown', 'rejected']:
            state = acknowledge(Intake(), revision=0, outcome=outcome)
            self.assertEqual(state.stage, 'held')
            self.assertIsNone(pending(state))
            self.assertFalse(state.ready_for_availability)

    def test_invalid_answer_stays_on_question(self):
        state = self.sent(self.begin())
        for choice in ['CONFIRMAR', '', '9', '1 e 2', 1]:
            self.assertEqual(answer(state, revision=state.revision, choice=choice), state)

    def test_stop_and_human_never_offer(self):
        for human in [False, True]:
            state = stop(self.sent(self.begin()), human=human)
            self.assertIsNone(pending(state))
            self.assertFalse(state.ready_for_availability)
            self.assertEqual(answer(state, revision=state.revision, choice='1'), state)


if __name__ == '__main__':
    unittest.main()
