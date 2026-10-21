"""Strict Google HTTP JSON decoding. Fully mocked: no real network or tokens.

These tests target the private GET-only transport boundary. Duplicate JSON keys
or non-standard numeric constants must NEVER become availability evidence.
"""
import unittest
from unittest.mock import patch

from nexus_adaptacao.google_readonly import _http_get_json, CalendarReadOnlyError


URI = ("https://www.googleapis.com/calendar/v3/calendars/"
       "offline%40group.calendar.google.com/events?maxResults=2500")
HEADERS = {"Authorization": "Bearer FICTIONAL_TOKEN_NEVER_USED_OUTSIDE_TEST",
           "Accept": "application/json"}


class _FakeHTTPResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size):
        return self.payload


class _FakeHTTPSOpener:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return _FakeHTTPResponse(self.payload)


class GoogleStrictJSONTests(unittest.TestCase):
    def decode(self, raw):
        opener = _FakeHTTPSOpener(raw.encode("utf-8"))
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   return_value=opener) as factory:
            try:
                result = _http_get_json(URI, HEADERS)
                return result
            finally:
                factory.assert_called_once()
                self.assertEqual(len(opener.requests), 1)
                req, timeout = opener.requests[0]
                self.assertEqual(req.get_method(), "GET")
                self.assertEqual(timeout, 15)

    def test_01_regular_empty_events_json_is_allowed(self):
        self.assertEqual(self.decode('{"items":[]}'), {"items": []})

    def test_02_top_level_duplicate_items_are_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.decode('{"items":[],"items":[{"id":"mock"}]}')

    def test_03_nested_duplicate_event_id_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.decode('{"items":[{"id":"first","id":"second"}]}')

    def test_04_duplicate_identical_key_is_still_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.decode('{"items":[],"items":[]}')

    def test_05_nan_in_provider_json_is_not_a_number(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.decode('{"items":[],"unexpected":NaN}')

    def test_06_infinity_and_negative_infinity_are_rejected(self):
        for invalid in ("Infinity", "-Infinity"):
            with self.subTest(value=invalid):
                with self.assertRaises(CalendarReadOnlyError):
                    self.decode('{"items":[],"unexpected":' + invalid + '}')

    def test_07_error_text_cannot_echo_private_event_details(self):
        private = "FICTIONAL_PRIVATE_PATIENT_LABEL"
        malformed = ('{"items":[{"summary":"' + private +
                     '","summary":"another"}]}')
        with self.assertRaises(CalendarReadOnlyError) as failure:
            self.decode(malformed)
        self.assertNotIn(private, str(failure.exception))
        self.assertNotIn(HEADERS["Authorization"], str(failure.exception))


if __name__ == "__main__":
    unittest.main()
