import hashlib
import hmac
import json
import unittest
from scripts.v7_whatsapp_answer_intake import inspect_answer, question_token


class AnswerIntakeTests(unittest.TestCase):
    def setUp(self):
        self.event = {"id": "wamid.answer", "from": "5511999999999",
                      "type": "text", "timestamp": "110",
                      "context": {"id": "wamid.prompt"}, "text": {"body": "1"}}
        self.args = dict(app_secret=b"a"*32, digest_key=b"d"*32,
                         clinic_id="solo", phone_id="123456", sender="5511999999999",
                         prompt_id="wamid.prompt", revision=3, choices=("1", "2"),
                         prompt_sent_at=100, now=120, enabled=True)

    def call(self, bad_signature=False):
        raw = json.dumps({"object": "whatsapp_business_account", "entry": [
            {"changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp", "metadata": {"phone_number_id": "123456"},
                "messages": [self.event]}}]}]}).encode()
        sig = "sha256=" + hmac.new(b"a"*32, raw, hashlib.sha256).hexdigest()
        return inspect_answer(raw, sig if not bad_signature else "sha256="+"0"*64,
                              **self.args)

    def test_valid_and_replay_has_same_digest(self):
        first = self.call()
        self.assertEqual((first.choice, first.revision), ("1", 3))
        self.assertEqual(first, self.call())
        self.assertNotIn(self.event["from"], repr(first))

    def test_rejects_old_or_unquoted_question(self):
        for context in ({}, {"id": "wamid.old"}):
            self.event["context"] = context
            with self.assertRaises(PermissionError): self.call()

    def test_rejects_wrong_sender(self):
        self.event["from"] = "5511888888888"
        with self.assertRaises(PermissionError): self.call()

    def test_rejects_bad_signature(self):
        with self.assertRaises(PermissionError): self.call(True)

    def test_rejects_voice_and_invalid_choices(self):
        for kind, body in (("audio", "1"), ("text", "3"), ("text", "sim")):
            self.event["type"] = kind
            self.event["text"]["body"] = body
            with self.assertRaises(PermissionError): self.call()

    def test_rejects_before_prompt_and_future(self):
        for stamp in ("99", "121"):
            self.event["timestamp"] = stamp
            with self.assertRaises(PermissionError): self.call()

    def test_expired_or_disabled(self):
        for changes in ({"now": 1001}, {"enabled": False}, {"revision": True}):
            original = self.args.copy()
            self.args.update(changes)
            with self.assertRaises(PermissionError): self.call()
            self.args = original

    def test_distinct_provider_events_have_distinct_digest(self):
        first = self.call()
        self.event["id"] = "wamid.other"
        self.assertNotEqual(first.event_digest, self.call().event_digest)

    def button(self, **changes):
        binding = dict(digest_key=b'd'*32,conversation_ref='run-v7',clinic_id='solo',
                       sender='5511999999999',revision=3,choice='2')
        binding.update(changes)
        self.event['type'] = 'interactive'
        self.event.pop('text', None)
        self.event.pop('context', None)
        self.event['interactive'] = {'type':'button_reply','button_reply':{'id':question_token(**binding)}}
        self.args['conversation_ref'] = 'run-v7'

    def test_signed_question_button_needs_no_quoted_numeric_text(self):
        self.button()
        self.assertEqual(self.call().choice, '2')

    def test_button_cannot_cross_question_run_or_sender(self):
        for changes in ({'revision':2},{'conversation_ref':'another-run'},{'sender':'5511888888888'}):
            self.button(**changes)
            with self.assertRaises(PermissionError): self.call()

    def test_button_with_conflicting_context_is_rejected(self):
        self.button()
        self.event['context'] = {'id':'wamid.old'}
        with self.assertRaises(PermissionError): self.call()


if __name__ == "__main__":
    unittest.main()

