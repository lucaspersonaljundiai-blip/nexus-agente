"""Strict Google Calendar HTTP transport tests: 100% offline, no real token.

An HTTP redirect must NOT forward an Authorization bearer token to the URL
specified by an upstream server or intermediary. Incomplete 206 and HTML
responses must never be interpreted as an empty calendar.
"""
from contextlib import contextmanager
import json
from unittest.mock import patch
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPSHandler, ProxyHandler

from nexus_adaptacao.google_readonly import (
    _NoGoogleRedirect, _http_get_json, CalendarReadOnlyError,
)

GOOGLE = "https://www.googleapis.com/calendar/v3/calendars/mock%40example.com/events"
HEADER = {"Authorization": "Bearer FAKE-CREDENTIAL-DO-NOT-SEND", "Accept": "application/json"}


class MockHTTPResponse:
    def __init__(self, content=b'{"items":[]}', status=200):
        self.content = content
        self.status = status
        self.read_count = 0
        self.limit = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, n):
        self.read_count += 1
        self.limit = n
        return self.content[:n]


class MockOpener:
    def __init__(self, result=None, error=None):
        self.result = result or MockHTTPResponse()
        self.error = error
        self.calls = []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if self.error:
            raise self.error
        return self.result


class NoBearerLeakTransportTests(unittest.TestCase):
    def guarded(self, opener, *, url=GOOGLE, headers=None):
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   return_value=opener) as builder:
            if isinstance(url, str) and "evil" in url:
                # Rejected endpoint must not even construct or invoke the opener.
                with self.assertRaises(CalendarReadOnlyError):
                    _http_get_json(url, headers or HEADER)
                builder.assert_not_called()
                return
            result = _http_get_json(url, headers or HEADER)
            builder.assert_called_once()
            self.assertEqual(len(builder.call_args.args), 3)
            self.assertIsInstance(builder.call_args.args[0], _NoGoogleRedirect)
            self.assertIsInstance(builder.call_args.args[1], ProxyHandler)
            self.assertEqual(builder.call_args.args[1].proxies, {})
            self.assertIsInstance(builder.call_args.args[2], HTTPSHandler)
            self.assertEqual(builder.call_args.args[2]._debuglevel, 0)
            return result

    def test_happy_path_get_only_fixed_google_host(self):
        opener = MockOpener()
        self.assertEqual(self.guarded(opener), {"items":[]})
        request, timeout = opener.calls[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, GOOGLE)
        self.assertEqual(request.get_header("Authorization"), HEADER["Authorization"])
        self.assertEqual(timeout, 15)
        self.assertEqual(opener.result.limit, 3_000_001)

    def test_redirect_request_is_never_generated(self):
        redirect = _NoGoogleRedirect()
        request = Request(GOOGLE, headers=HEADER, method="GET")
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                next_request = redirect.redirect_request(
                    request, None, code, "Moved", {"Location": "https://evil.example/steal"},
                    "https://evil.example/steal")
                self.assertIsNone(next_request)

    def test_http_302_is_sanitized_and_no_new_request(self):
        redirect = HTTPError(GOOGLE, 302, "Moved to unsafe", {}, None)
        opener = MockOpener(error=redirect)
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError) as ctx:
                _http_get_json(GOOGLE, HEADER)
        self.assertEqual(len(opener.calls),1)
        self.assertNotIn("FAKE-CREDENTIAL",str(ctx.exception))
        self.assertNotIn("unsafe",str(ctx.exception))

    def test_each_redirect_status_is_rejected(self):
        for code in (301,302,303,307,308):
            with self.subTest(code=code):
                opener=MockOpener(error=HTTPError(GOOGLE,code,"secret",{},None))
                with patch("nexus_adaptacao.google_readonly.build_opener",
                           return_value=opener):
                    with self.assertRaises(CalendarReadOnlyError) as ctx:
                        _http_get_json(GOOGLE,HEADER)
                    self.assertIn("Redirecionamento",str(ctx.exception))

    def test_incomplete_206_is_rejected_before_json_parse(self):
        opener=MockOpener(MockHTTPResponse(b'{"items":[]}',status=206))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE,HEADER)
        self.assertEqual(opener.result.read_count,0)

    def test_unexpected_2xx_status_is_rejected(self):
        for status in (201,202,203,204,205,207):
            with self.subTest(status=status):
                opener=MockOpener(MockHTTPResponse(status=status))
                with patch("nexus_adaptacao.google_readonly.build_opener",
                           return_value=opener):
                    with self.assertRaises(CalendarReadOnlyError):
                        _http_get_json(GOOGLE,HEADER)

    def test_large_response_is_rejected(self):
        opener=MockOpener(MockHTTPResponse(b"x"*3_000_001))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE,HEADER)
        self.assertEqual(opener.result.limit,3_000_001)

    def test_invalid_json_does_not_become_empty_agenda(self):
        opener=MockOpener(MockHTTPResponse(b"<html>sign in</html>"))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE,HEADER)

    def test_json_array_cannot_be_interpreted_as_calendar_response(self):
        opener=MockOpener(MockHTTPResponse(b'[]'))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE,HEADER)

    def test_http_401_does_not_echo_sensitive_body(self):
        opener=MockOpener(error=HTTPError(GOOGLE,401,"SECRET KEY",{},None))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError) as ctx:
                _http_get_json(GOOGLE,HEADER)
        self.assertEqual(str(ctx.exception),"Google Agenda indisponível (HTTP 401)")
        self.assertNotIn("SECRET",str(ctx.exception))

    def test_network_exception_is_sanitized(self):
        opener=MockOpener(error=URLError("TOKEN-AND-HOST-SECRET"))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError) as ctx:
                _http_get_json(GOOGLE,HEADER)
        self.assertNotIn("TOKEN",str(ctx.exception))
        self.assertEqual(len(opener.calls),1)

    def test_http_endpoint_must_be_https(self):
        opener=MockOpener()
        with patch("nexus_adaptacao.google_readonly.build_opener") as builder:
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE.replace("https://","http://"),HEADER)
            builder.assert_not_called()

    def test_external_redirect_destination_never_accepted_as_input(self):
        self.guarded(MockOpener(),url="https://evil.example/steal")

    def test_malicious_google_lookalike_host_denied(self):
        self.guarded(MockOpener(),url="https://www.googleapis.com.evil.example/calendar/v3/calendars/x/events")

    def test_unexpected_google_api_path_denied(self):
        opener=MockOpener()
        with patch("nexus_adaptacao.google_readonly.build_opener") as builder:
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json("https://www.googleapis.com/oauth2/v3/userinfo",HEADER)
            builder.assert_not_called()

    def test_google_hostname_case_normalization_ok(self):
        opener=MockOpener()
        result=self.guarded(opener,url=GOOGLE.replace("www.googleapis.com","WWW.GOOGLEAPIS.COM"))
        self.assertEqual(result,{"items":[]})

    def test_nonstandard_port_rejected(self):
        opener=MockOpener()
        with patch("nexus_adaptacao.google_readonly.build_opener") as builder:
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE.replace("www.googleapis.com",
                                              "www.googleapis.com:8443"),HEADER)
            builder.assert_not_called()

    def test_credentials_in_url_rejected_even_on_google_domain(self):
        opener=MockOpener()
        with patch("nexus_adaptacao.google_readonly.build_opener") as builder:
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(GOOGLE.replace("https://",
                                              "https://token:token@"),HEADER)
            builder.assert_not_called()

    def test_valid_google_response_can_hold_one_busy_event(self):
        payload={"items":[{"id":"fake_event","start":{"dateTime":"2026-10-23T10:00:00-03:00"},
                           "end":{"dateTime":"2026-10-23T11:00:00-03:00"}}]}
        opener=MockOpener(MockHTTPResponse(json.dumps(payload).encode()))
        self.assertEqual(self.guarded(opener),payload)

    def test_gibberish_dns_transport_error_cannot_claim_success(self):
        opener=MockOpener(error=OSError("hostname with a fake credential"))
        with patch("nexus_adaptacao.google_readonly.build_opener",return_value=opener):
            with self.assertRaises(CalendarReadOnlyError) as ctx:
                _http_get_json(GOOGLE,HEADER)
        self.assertNotIn("hostname",str(ctx.exception))


if __name__=="__main__":
    unittest.main()
