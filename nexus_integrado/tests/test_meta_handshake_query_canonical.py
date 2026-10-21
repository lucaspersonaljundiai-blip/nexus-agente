"""Offline-only rejection of ambiguous Meta subscription GET queries."""
import unittest
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_handshake import verify_meta_subscription_query


SECRET = "fictional-meta-verify-token-0123456789-NEVER-DEPLOY"
VALUES = {"hub.mode": "subscribe",
          "hub.verify_token": SECRET,
          "hub.challenge": "0123456789"}


def query():
    return urlencode(VALUES)


class MetaCanonicalQueryTests(unittest.TestCase):
    def verify(self, raw):
        return verify_meta_subscription_query(
            raw_query=raw, configured_verify_token=SECRET)

    def test_valid_canonical_query(self):
        result = self.verify(query())
        self.assertEqual(result["body"], "0123456789")
        self.assertEqual(result["messages_sent"], 0)

    def test_explicitly_percent_encoded_numeric_challenge_remains_valid(self):
        raw = query().replace("hub.challenge=0123456789",
                              "hub.challenge=%30%31%32%33%34%35%36%37%38%39")
        self.assertEqual(self.verify(raw)["body"], "0123456789")

    def test_encoded_key_name_is_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query().replace("hub.mode=", "%68ub.mode=", 1))

    def test_encoded_dot_in_key_is_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query().replace("hub.challenge=", "hub%2Echallenge=", 1))

    def test_literal_trailing_ampersand_not_silently_ignored(self):
        with self.assertRaises(ValueError):
            self.verify(query() + "&")

    def test_literal_empty_field_not_silently_ignored(self):
        with self.assertRaises(ValueError):
            self.verify("&" + query())

    def test_malformed_percent_escape_rejected_on_verify_token(self):
        with self.assertRaises(ValueError):
            self.verify(query().replace(
                "hub.verify_token=", "hub.verify_token=%GG", 1))

    def test_percent_escape_without_two_hex_digits_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query().replace(
                "hub.challenge=0123456789", "hub.challenge=%3", 1))

    def test_percent_escape_followed_by_nonhex_digit_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query().replace(
                "hub.challenge=0123456789", "hub.challenge=%3Z", 1))

    def test_url_fragment_separator_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query() + "#unexpected")

    def test_raw_newline_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(query() + "\n")

    def test_duplicate_encoded_and_literal_name_rejected(self):
        raw = query().replace("hub.mode=subscribe",
                              "hub.mode=subscribe&hub%2Emode=subscribe")
        with self.assertRaises(ValueError):
            self.verify(raw)

    def test_valid_wrong_secret_still_fails_closed(self):
        raw = query().replace(SECRET, "wrong-token")
        with self.assertRaises(PermissionError) as ctx:
            self.verify(raw)
        self.assertNotIn(SECRET, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
