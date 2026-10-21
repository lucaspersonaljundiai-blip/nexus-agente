"""Official-shaped Meta webhook subscription GET verification, no actual network."""
import unittest
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_handshake import verify_meta_subscription_query

TOKEN="nexus-only-fictional-test-verify-token-1234567890"


def challenge(**changes):
    values={"hub.mode":"subscribe","hub.verify_token":TOKEN,"hub.challenge":"24983457"}
    values.update(changes)
    return urlencode(values)


class MetaWebhookHandshakeTests(unittest.TestCase):
    def verify(self, query=None, **changes):
        return verify_meta_subscription_query(
            raw_query=query if query is not None else challenge(),
            configured_verify_token=changes.get("configured_verify_token",TOKEN))

    def test_valid_challenge_returned_as_plain_text(self):
        result=self.verify()
        self.assertEqual(result["http_status"],200)
        self.assertEqual(result["content_type"],"text/plain; charset=utf-8")
        self.assertEqual(result["body"],"24983457")
        self.assertTrue(result["verification_only"])

    def test_request_does_not_connect_app_or_send_messages(self):
        result=self.verify()
        self.assertFalse(result["whatsapp_app_connected_by_this_function"])
        self.assertEqual(result["messages_sent"],0)
        self.assertFalse(result["patient_data_processed"])

    def test_configured_verify_token_never_in_response(self):
        result=self.verify()
        self.assertNotIn(TOKEN,repr(result))

    def test_valid_arbitrary_numeric_challenge(self):
        result=self.verify(query=challenge(**{"hub.challenge":"0123456789"}))
        self.assertEqual(result["body"],"0123456789")

    def test_invalid_token_denied_without_challenge(self):
        with self.assertRaises(PermissionError) as ctx:
            self.verify(query=challenge(**{"hub.verify_token":"not-the-real-test-token"}))
        self.assertNotIn(TOKEN,str(ctx.exception))

    def test_wrong_mode_denied(self):
        with self.assertRaises(PermissionError):
            self.verify(query=challenge(**{"hub.mode":"unsubscribe"}))

    def test_duplicate_verify_token_denied(self):
        query=challenge()+"&hub.verify_token="+TOKEN
        with self.assertRaises(ValueError):
            self.verify(query=query)

    def test_duplicate_challenge_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"&hub.challenge=999")

    def test_duplicate_mode_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"&hub.mode=subscribe")

    def test_unknown_parameter_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"&patient_phone=555")

    def test_missing_challenge_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=urlencode({"hub.mode":"subscribe",
                                      "hub.verify_token":TOKEN}))

    def test_empty_challenge_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge(**{"hub.challenge":""}))

    def test_non_numeric_challenge_denied(self):
        for answer in ("abc","1 2","-42","1.23","<script>","é"):
            with self.subTest(answer=answer),self.assertRaises(ValueError):
                self.verify(query=challenge(**{"hub.challenge":answer}))

    def test_overlong_challenge_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge(**{"hub.challenge":"1"*129}))

    def test_untrusted_query_key_cannot_appear_extra(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"&hub.verify_token.evil="+TOKEN)

    def test_query_parse_strict_no_equal_sign(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"&extra")

    def test_query_malformed_unicode_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge().replace("24983457","%FF"))

    def test_configuration_short_secret_denied(self):
        with self.assertRaises(ValueError):
            self.verify(configured_verify_token="short")

    def test_configuration_secret_with_whitespace_denied(self):
        with self.assertRaises(ValueError):
            self.verify(configured_verify_token="contains space "+TOKEN)

    def test_configuration_secret_cannot_be_boolean(self):
        with self.assertRaises(ValueError):
            self.verify(configured_verify_token=True)

    def test_empty_query_is_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query="")

    def test_query_with_question_mark_is_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query="?"+challenge())

    def test_overlong_query_is_denied(self):
        with self.assertRaises(ValueError):
            self.verify(query=challenge()+"a"*5000)

    def test_urlencoded_token_matching(self):
        result=self.verify(query=challenge(**{"hub.challenge":"55555"}))
        self.assertEqual(result["body"],"55555")

    def test_wrong_configured_token_denied_without_detail(self):
        with self.assertRaises(PermissionError) as ctx:
            self.verify(configured_verify_token="an-entirely-different-token-long-enough-123")
        self.assertNotIn(TOKEN,str(ctx.exception))

    def test_blank_supplied_token_denied(self):
        with self.assertRaises(PermissionError):
            self.verify(query=challenge(**{"hub.verify_token":""}))


if __name__=="__main__":
    unittest.main()
