"""Image authority with fake PostgreSQL and HTTP; no external I/O."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.v8_session_image import (
    GRAPH_VERSION, IMAGE_SHA, IMAGE_SIZE, MAX_METADATA_BYTES, PHONE,
    ImageUnavailable, SessionImageAuthority, _NoRedirect, validate_presentation,
)


NOW = datetime(2026, 11, 19, 23, 0, tzinfo=timezone.utc)
UPDATED = NOW - timedelta(days=1)
MEDIA = "9876543210987"
TOKEN = "fake-private-token-" + "x" * 40


def registry_row(**changes):
    fields = dict(phone_id=PHONE, asset_sha256=IMAGE_SHA, asset_size=IMAGE_SIZE,
                  state="READY", media_id=MEDIA, updated_at=UPDATED)
    fields.update(changes)
    return tuple(fields.values())


def descriptor(**changes):
    result = dict(version=1, asset_sha256=IMAGE_SHA, media_id=MEDIA,
                  expires_at=(UPDATED + timedelta(days=29)).isoformat(timespec="microseconds").replace("+00:00", "Z"))
    result.update(changes)
    return result


def metadata(**changes):
    result = dict(id=MEDIA, messaging_product="whatsapp", mime_type="image/png",
                  sha256=IMAGE_SHA, file_size=IMAGE_SIZE, url="https://private.invalid/do-not-fetch")
    result.update(changes)
    return result


class Registry:
    def __init__(self):
        self.row = registry_row()
        self.calls, self.closed, self.queries = 0, 0, []
        self.error = None

    def connect(self):
        self.calls += 1
        if self.error:
            raise self.error
        registry = self

        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def execute(self, sql, params):
                registry.queries.append((sql, params))
                if not sql.startswith("SELECT ") or ";" in sql:
                    raise AssertionError("Only a single SELECT is allowed")
            def fetchone(self): return registry.row

        class Connection:
            def cursor(self): return Cursor()
            def close(self): registry.closed += 1

        return Connection()


class Response:
    def __init__(self, request, payload, *, status=200, url=None, raw=None):
        self.status, self.url = status, request.full_url if url is None else url
        self.raw = json.dumps(payload).encode() if raw is None else raw
        self.read_limits = []
        self.closed = False

    def __enter__(self): return self
    def __exit__(self, *_): self.closed = True
    def geturl(self): return self.url
    def read(self, limit):
        self.read_limits.append(limit)
        return self.raw[:limit]


class Meta:
    def __init__(self):
        self.payload, self.status, self.url, self.raw = metadata(), 200, None, None
        self.calls, self.responses = [], []
        self.error = self.on_open = None

    def __call__(self, request, *, timeout):
        self.calls.append((request, timeout))
        if self.on_open:
            self.on_open()
        if self.error:
            raise self.error
        response = Response(request, self.payload, status=self.status, url=self.url, raw=self.raw)
        self.responses.append(response)
        return response


class SessionImageTests(unittest.TestCase):
    def setUp(self):
        self.db, self.meta, self.now = Registry(), Meta(), NOW
        self.authority = SessionImageAuthority(self.db.connect, TOKEN, PHONE, True,
                                               opener=self.meta, clock=lambda: self.now)

    def test_construction_and_binding_are_pure_and_repr_is_private(self):
        def forbidden(): raise AssertionError("construction must not call dependencies")
        with patch("scripts.v8_session_image.urllib.request.build_opener") as build:
            authority = SessionImageAuthority(forbidden, TOKEN, PHONE, True, opener=self.meta, clock=forbidden)
            self.assertTrue(authority.permits_binding(access_token=TOKEN, graph_version=GRAPH_VERSION, phone_id=PHONE))
            self.assertFalse(authority.permits_binding(access_token=TOKEN + "x", graph_version=GRAPH_VERSION, phone_id=PHONE))
            self.assertFalse(authority.permits_binding(access_token=TOKEN, graph_version="v28.0", phone_id=PHONE))
            self.assertFalse(authority.permits_binding(access_token=TOKEN, graph_version=GRAPH_VERSION, phone_id="11111111111"))
            self.assertFalse(authority.permits_binding(access_token="é" * 40, graph_version=GRAPH_VERSION, phone_id=PHONE))
            build.assert_not_called()
        self.assertNotIn(TOKEN, repr(authority))
        self.assertNotIn(PHONE, repr(authority))
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_bad_config_rejects_foreign_phone_and_header_injection_without_io(self):
        for kwargs in (dict(phone_id="11111111111"), dict(access_token=TOKEN + "\r\nInjected: yes"),
                       dict(enabled=1), dict(clock=None), dict(opener=object()), dict(connect=None)):
            with self.subTest(kwargs=tuple(kwargs)):
                args = dict(connect=self.db.connect, access_token=TOKEN, phone_id=PHONE, enabled=True,
                            opener=self.meta, clock=lambda: NOW)
                args.update(kwargs)
                with self.assertRaises(ImageUnavailable): SessionImageAuthority(**args)
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_resolve_uses_exact_readonly_registry_and_metadata_get(self):
        self.assertEqual(self.authority.resolve(), descriptor())
        sql, params = self.db.queries[0]
        self.assertEqual(params, (PHONE, IMAGE_SHA, IMAGE_SIZE))
        self.assertIn("state='READY'", sql)
        self.assertIn("interval '29 days'", sql)
        self.assertEqual(self.db.closed, 1)
        request, timeout = self.meta.calls[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, f"https://graph.facebook.com/v27.0/{MEDIA}?phone_number_id={PHONE}")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, request.full_url)
        self.assertEqual(timeout, 5)
        self.assertEqual(self.meta.responses[0].read_limits, [MAX_METADATA_BYTES + 1])
        self.assertTrue(self.meta.responses[0].closed)
        self.assertEqual(len(self.meta.calls), 1)  # Never follows the download URL.

    def test_hex_and_base64_hashes_and_decimal_sizes_are_supported(self):
        for checksum in (IMAGE_SHA, IMAGE_SHA.upper(), base64.b64encode(bytes.fromhex(IMAGE_SHA)).decode()):
            for size in (IMAGE_SIZE, str(IMAGE_SIZE)):
                with self.subTest(checksum=checksum[:5], size_type=type(size).__name__):
                    self.meta.payload = metadata(sha256=checksum, file_size=size)
                    self.assertEqual(self.authority.resolve(), descriptor())

    def test_invalid_registry_rows_are_denied_before_http(self):
        variants = [None, registry_row(phone_id="11111111111"), registry_row(asset_sha256="a" * 64),
                    registry_row(asset_size=IMAGE_SIZE + 1), registry_row(asset_size=str(IMAGE_SIZE)),
                    registry_row(state="REJECTED"), registry_row(state="ATTEMPTED"),
                    registry_row(media_id="bad/id"), registry_row(media_id=123456), registry_row(media_id="1" * 41),
                    registry_row(updated_at=None), registry_row(updated_at=NOW.replace(tzinfo=None)),
                    registry_row(updated_at=NOW + timedelta(microseconds=1)),
                    registry_row(updated_at=NOW - timedelta(days=29)),
                    registry_row(updated_at=NOW - timedelta(days=30))]
        for row in variants:
            with self.subTest(index=variants.index(row)):
                self.db.row = row
                with self.assertRaises(ImageUnavailable): self.authority.resolve()
        self.assertEqual(self.meta.calls, [])

    def test_one_microsecond_inside_registry_deadline_is_valid(self):
        self.db.row = registry_row(updated_at=NOW - timedelta(days=29) + timedelta(microseconds=1))
        self.assertEqual(self.authority.resolve()["expires_at"], "2026-11-19T23:00:00.000001Z")

    def test_provider_must_attest_the_exact_asset_not_just_png(self):
        variants = [dict(id="1111122222333"), dict(id=int(MEDIA)), dict(messaging_product="other"),
                    dict(mime_type="image/jpeg"), dict(mime_type="image/png; other=true"),
                    dict(sha256="a" * 64), dict(sha256=base64.b64encode(b"x" * 32).decode()),
                    dict(sha256="!" * 44), dict(sha256=None), dict(file_size=IMAGE_SIZE + 1),
                    dict(file_size=float(IMAGE_SIZE)), dict(file_size=True), dict(file_size="01921134")]
        for changes in variants:
            with self.subTest(fields=tuple(changes)):
                self.meta.payload = metadata(**changes)
                with self.assertRaises(ImageUnavailable): self.authority.resolve()

    def test_bounded_json_rejects_oversize_duplicates_invalid_constants_and_non_objects(self):
        valid = json.dumps(metadata()).encode()
        for raw in (valid + b" " * MAX_METADATA_BYTES, b'{"id":"x","id":"y"}', b"[]", b"null", b"{", b"NaN"):
            with self.subTest(length=len(raw)):
                self.meta.raw = raw
                with self.assertRaises(ImageUnavailable): self.authority.resolve()
        self.meta.raw = valid + b" " * (MAX_METADATA_BYTES - len(valid))
        self.assertEqual(self.authority.resolve(), descriptor())

    def test_http_errors_and_redirect_status_never_read_body_or_retry(self):
        for status in (301, 302, 303, 307, 308, 400, 401, 403, 429, 500):
            with self.subTest(status=status):
                self.meta.status = status
                before = len(self.meta.calls)
                with self.assertRaises(ImageUnavailable): self.authority.resolve()
                self.assertEqual(len(self.meta.calls), before + 1)
                self.assertEqual(self.meta.responses[-1].read_limits, [])

    def test_changed_final_url_is_rejected_even_with_injected_opener(self):
        self.meta.url = "https://another.invalid/metadata"
        with self.assertRaises(ImageUnavailable): self.authority.resolve()
        self.assertEqual(len(self.meta.calls), 1)
        self.assertEqual(self.meta.responses[0].read_limits, [])

    def test_default_opener_installs_redirect_denial(self):
        class Opener:
            def __init__(self, callback): self.open = callback
        authority = SessionImageAuthority(self.db.connect, TOKEN, PHONE, True, clock=lambda: NOW)
        with patch("scripts.v8_session_image.urllib.request.build_opener", return_value=Opener(self.meta)) as build:
            self.assertEqual(authority.resolve(), descriptor())
        handler = build.call_args.args[0]
        self.assertIsInstance(handler, _NoRedirect)
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://another.invalid"))

    def test_errors_have_no_secret_output_or_exception_chain(self):
        for target in (self.db, self.meta):
            for error in (RuntimeError(TOKEN + PHONE), HTTPError("https://private.invalid/" + TOKEN, 403, TOKEN, {}, None)):
                with self.subTest(target=type(target).__name__, error=type(error).__name__):
                    target.error = error
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        with self.assertRaises(ImageUnavailable) as caught: self.authority.resolve()
                    self.assertIsNone(caught.exception.__context__)
                    self.assertIsNone(caught.exception.__cause__)
                    self.assertNotIn(TOKEN, str(caught.exception))
                    self.assertNotIn(PHONE, str(caught.exception))
                    self.assertEqual(out.getvalue() + err.getvalue(), "")
                    target.error = None

    def test_disabled_authority_never_reads_and_cannot_permit_binding(self):
        authority = SessionImageAuthority(self.db.connect, TOKEN, PHONE, False, opener=self.meta, clock=lambda: NOW)
        with self.assertRaises(ImageUnavailable): authority.resolve()
        self.assertFalse(authority.verify(descriptor()))
        self.assertFalse(authority.permits_binding(access_token=TOKEN, graph_version=GRAPH_VERSION, phone_id=PHONE))
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_verify_repeats_registry_and_http_without_cached_attestation(self):
        presentation = self.authority.resolve()
        self.assertTrue(self.authority.verify(presentation))
        self.assertEqual(self.db.calls, 2)
        self.assertEqual(len(self.meta.calls), 2)
        self.meta.payload = metadata(sha256="a" * 64)
        self.assertFalse(self.authority.verify(presentation))
        self.assertEqual(self.db.calls, 3)
        self.assertEqual(len(self.meta.calls), 3)

    def test_verify_rejects_revoked_or_replaced_registration_and_deadline_extension(self):
        presentation = self.authority.resolve()
        for row in (registry_row(state="REJECTED"), registry_row(media_id="1111122222333"),
                    registry_row(updated_at=UPDATED + timedelta(minutes=1))):
            with self.subTest(row=row[3]):
                self.db.row = row
                self.assertFalse(self.authority.verify(presentation))
        self.assertEqual(len(self.meta.calls), 1)

    def test_verify_expired_or_forged_descriptor_never_performs_http(self):
        past = descriptor(expires_at=NOW.isoformat())
        self.assertFalse(self.authority.verify(past))
        self.assertFalse(self.authority.verify(descriptor(version=True)))
        self.assertFalse(self.authority.verify(descriptor(asset_sha256="a" * 64)))
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_expiration_or_clock_rollback_during_get_is_denied(self):
        for finish in (UPDATED + timedelta(days=29), NOW - timedelta(seconds=1)):
            with self.subTest(finish=finish.isoformat()):
                self.now = NOW
                self.meta.on_open = lambda: setattr(self, "now", finish)
                with self.assertRaises(ImageUnavailable): self.authority.resolve()

    def test_pure_validation_canonicalizes_without_expiry_or_input_mutation(self):
        value = descriptor(expires_at="2020-01-01T00:00:00+00:00")
        copied = validate_presentation(value)
        self.assertEqual(copied["expires_at"], "2020-01-01T00:00:00.000000Z")
        self.assertEqual(value["expires_at"], "2020-01-01T00:00:00+00:00")
        self.assertIsNot(value, copied)

    def test_pure_validation_has_strict_shape_types_hash_and_utc(self):
        cases = [None, [], {**descriptor(), "extra": "not allowed"}, descriptor(version=True),
                 descriptor(version=2), descriptor(asset_sha256=IMAGE_SHA.upper()), descriptor(media_id=123456),
                 descriptor(media_id="1234"), descriptor(media_id="12345/anything"),
                 descriptor(expires_at="2026-11-19"), descriptor(expires_at="2026-11-19T12:00:00"),
                 descriptor(expires_at="2026-11-19T12:00:00+03:00"), descriptor(expires_at="2026-99-19T12:00:00Z")]
        for value in cases:
            with self.subTest(index=cases.index(value)):
                with self.assertRaises(PermissionError): validate_presentation(value)


if __name__ == "__main__":
    unittest.main()
