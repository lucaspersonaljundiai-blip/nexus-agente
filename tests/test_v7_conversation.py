import unittest
from scripts.v7_conversation import Conversation, pending, acknowledge, answer, stop, to_dict, from_dict


class ConversationTests(unittest.TestCase):
    def sent(self, state):
        return acknowledge(state, revision=state.revision, outcome='accepted')

    def first_question(self):
        state = Conversation()
        for expected in ('image', 'text', 'audio'):
            self.assertEqual(pending(state).kind, expected)
            state = self.sent(state)
        self.assertEqual(pending(state).stage, 'motive')
        return state

    def test_audio_precedes_next_question_even_with_fast_answer(self):
        state = self.sent(self.first_question())
        revision = state.prompt_revision
        state = answer(state, prompt_revision=revision, choice='2')
        self.assertEqual((state.stage, state.phase, state.deferred_choice), ('motive', 'audio', '2'))
        self.assertEqual(pending(state).kind, 'audio')
        state = self.sent(state)
        self.assertEqual((state.stage, state.phase), ('visit', 'text'))

    def test_full_path_with_exams_and_audio_for_every_question(self):
        state = self.first_question()
        for stage, choice in (('motive', '1'), ('visit', '2'), ('exams', '1'), ('exam_kind', '3')):
            self.assertEqual((state.stage, pending(state).kind), (stage, 'text'))
            state = self.sent(state)
            self.assertEqual(pending(state).kind, 'audio')
            state = self.sent(state)
            self.assertIsNone(pending(state))
            state = answer(state, prompt_revision=state.prompt_revision, choice=choice)
        self.assertTrue(state.ready)
        self.assertEqual(len(state.answers), 4)

    def test_no_exams_skips_conditional_question(self):
        state = self.first_question()
        for choice in ('1', '1', '2'):
            state = self.sent(self.sent(state))
            state = answer(state, prompt_revision=state.prompt_revision, choice=choice)
        self.assertTrue(state.ready)
        self.assertEqual(len(state.answers), 3)

    def test_rejects_old_reply_and_receipt(self):
        state = self.sent(self.first_question())
        self.assertEqual(answer(state, prompt_revision=-1, choice='1'), state)
        self.assertEqual(acknowledge(state, revision=0, outcome='accepted'), state)

    def test_stop_discards_deferred_answer(self):
        state = self.sent(self.first_question())
        state = answer(state, prompt_revision=state.prompt_revision, choice='1')
        state = stop(state)
        self.assertIsNone(state.deferred_choice)
        self.assertIsNone(pending(state))

    def test_unknown_audio_holds_instead_of_advancing(self):
        state = self.sent(self.first_question())
        state = acknowledge(state, revision=state.revision, outcome='unknown')
        self.assertEqual(state.stage, 'held')
        self.assertIsNone(pending(state))

    def test_text_preference_is_persisted_and_skips_audio(self):
        state = Conversation(audio_enabled=False)
        state = self.sent(self.sent(state))
        self.assertEqual((state.stage, state.phase), ('motive', 'text'))
        state = self.sent(state)
        self.assertEqual(state.phase, 'waiting')
        self.assertEqual(from_dict(to_dict(state)), state)

    def test_second_fast_reply_cannot_replace_first_choice(self):
        state = self.sent(self.first_question())
        first = answer(state, prompt_revision=state.prompt_revision, choice='1')
        self.assertEqual(answer(first, prompt_revision=state.prompt_revision, choice='2'), first)


if __name__ == '__main__':
    unittest.main()
