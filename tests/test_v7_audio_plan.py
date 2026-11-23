import unittest

from scripts.v7_audio_plan import CLIPS, plan_audio


class AudioPlanTest(unittest.TestCase):
    def test_all_thirty_have_unique_exact_stages(self):
        self.assertEqual([row[0] for row in CLIPS], list(range(1, 31)))
        self.assertEqual(len({row[1] for row in CLIPS}), 30)

    def test_each_stage_maps_only_its_recording(self):
        for number, stage, _ in CLIPS:
            with self.subTest(stage=stage):
                result = plan_audio(stage, audio_preference=True)
                self.assertEqual(result.candidate_number, number)
                self.assertFalse(result.send_allowed)

    def test_incompatible_speech_requires_new_recording(self):
        for stage in ('motive', 'exams', 'slot_choice', 'summary_confirmation', 'booking_confirmed'):
            self.assertEqual(plan_audio(stage, audio_preference=True).status, 'REPLACEMENT_REQUIRED')

    def test_no_exam_kind_fallback_to_exams_or_welcome(self):
        result = plan_audio('exam_kind', audio_preference=True)
        self.assertEqual(result.status, 'MISSING_RECORDING')
        self.assertIsNone(result.candidate_number)

    def test_text_only_suppresses_every_clip(self):
        for _, stage, _ in CLIPS:
            result = plan_audio(stage)
            self.assertEqual(result.status, 'TEXT_ONLY')
            self.assertIsNone(result.candidate_number)

    def test_stop_overrides_all_stages_and_preferences(self):
        for _, stage, _ in CLIPS:
            result = plan_audio(stage, audio_preference=True, stopped=True)
            self.assertEqual(result.status, 'STOPPED')
            self.assertIsNone(result.candidate_number)

    def test_text_preference_ack_is_never_audio(self):
        self.assertEqual(plan_audio('text_only', audio_preference=True).status, 'TEXT_ONLY')

    def test_no_fuzzy_stage_matching(self):
        for stage in ('VISIT', 'visit ', 'confirmation', ''):
            self.assertEqual(plan_audio(stage, audio_preference=True).status, 'UNKNOWN_STAGE')

    def test_no_truthy_permission_coercion(self):
        for value in ('YES', 1, None):
            with self.assertRaises(ValueError):
                plan_audio('welcome', audio_preference=value)


if __name__ == '__main__':
    unittest.main()
