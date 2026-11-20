"""Pinned intake audio authority with local bytes, fake PostgreSQL and HTTP.

No provider calls, uploads, synthesis, sends, credentials or live state changes.
"""
import base64
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.v8_intake_audio import (
    APPROVED_NARRATION_REQUIRED, GRAPH_VERSION, MAX_METADATA_BYTES, PHONE,
    STATIC_AUDIO_ASSETS, ApprovedNarration, AudioUnavailable, IntakeAudioAuthority,
    _NoRedirect, readiness, validate_descriptor, validate_descriptor_for_snapshot,
)
from scripts.v8_intake_protocol import build_message
from tests.test_v8_intake_mode import versioned
from tests.test_v8_intake_protocol import KEY, NOW, PATIENT, iso, snapshot


ROOT = Path(__file__).resolve().parents[1]
UPDATED = NOW - timedelta(days=1)
MEDIA = "9876543210987"
TOKEN = "fake-private-token-" + "x" * 40


def descriptor(asset_stage="MODE", **changes):
    _, sha256, size = STATIC_AUDIO_ASSETS[asset_stage]
    result = dict(version=1, stage=asset_stage, asset_sha256=sha256, asset_size=size,
                  media_id=MEDIA, expires_at=iso(UPDATED + timedelta(days=29)))
    result.update(changes)
    return result


def registry_row(stage="MODE", **changes):
    value = descriptor(stage)
    result = dict(phone_id=PHONE, asset_sha256=value["asset_sha256"], asset_size=value["asset_size"],
                  state="READY", media_id=MEDIA, updated_at=UPDATED)
    result.update(changes)
    return tuple(result.values())


def metadata(stage="MODE", **changes):
    value = descriptor(stage)
    result = dict(id=MEDIA, messaging_product="whatsapp", mime_type="audio/mpeg",
                  sha256=value["asset_sha256"], file_size=value["asset_size"],
                  url="https://private.invalid/must-not-be-fetched")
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
                    raise AssertionError("Only a single SELECT is permitted")
            def fetchone(self): return registry.row

        class Connection:
            def cursor(self): return Cursor()
            def close(self): registry.closed += 1

        return Connection()


class Response:
    def __init__(self, request, payload, status, url, raw):
        self.status = status
        self.url = request.full_url if url is None else url
        self.raw = json.dumps(payload).encode() if raw is None else raw
        self.read_limits, self.closed = [], False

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
        response = Response(request, self.payload, self.status, self.url, self.raw)
        self.responses.append(response)
        return response


class IntakeAudioTests(unittest.TestCase):
    def setUp(self):
        self.db, self.meta, self.now = Registry(), Meta(), NOW
        self.authority = IntakeAudioAuthority(self.db.connect, TOKEN, PHONE, ROOT, True,
            opener=self.meta, clock=lambda: self.now)

    def select_media(self, stage):
        self.db.row, self.meta.payload = registry_row(stage), metadata(stage)

    def test_construction_binding_and_historical_validation_have_no_io_or_clock(self):
        def forbidden(*_args, **_kwargs):
            raise AssertionError("Pure operation attempted I/O")
        with patch("scripts.v8_intake_audio.load_audio_release", side_effect=forbidden), \
                patch("scripts.v8_intake_audio.urllib.request.build_opener", side_effect=forbidden), \
                patch.object(Path, "read_bytes", side_effect=forbidden):
            authority = IntakeAudioAuthority(forbidden, TOKEN, PHONE, ROOT, True,
                opener=forbidden, clock=forbidden)
            self.assertTrue(authority.permits_binding(TOKEN, GRAPH_VERSION, PHONE))
            self.assertFalse(authority.permits_binding(TOKEN + "x", GRAPH_VERSION, PHONE))
            self.assertFalse(authority.permits_binding(TOKEN, "v28.0", PHONE))
            self.assertFalse(authority.permits_binding(TOKEN, GRAPH_VERSION, "1111122222333"))
            self.assertFalse(authority.permits_binding("é" * 40, GRAPH_VERSION, PHONE))
            past = descriptor(expires_at="2020-01-01T00:00:00+00:00")
            result = validate_descriptor_for_snapshot(past, versioned("MODE"), purpose="OPENING")
            self.assertEqual(result["expires_at"], "2020-01-01T00:00:00.000000Z")
            self.assertEqual(past["expires_at"], "2020-01-01T00:00:00+00:00")
        self.assertNotIn(TOKEN, repr(authority))
        self.assertNotIn(PHONE, repr(authority))
        self.assertNotIn(str(ROOT), repr(authority))

    def test_invalid_configuration_is_denied_without_io(self):
        for changes in (dict(connect=None), dict(access_token=TOKEN + "\r\nInjected: yes"),
                        dict(phone_id="1111122222333"), dict(root=None), dict(root=""),
                        dict(enabled=1), dict(clock=None), dict(opener=object())):
            with self.subTest(fields=tuple(changes)):
                args = dict(connect=self.db.connect, access_token=TOKEN, phone_id=PHONE, root=ROOT,
                            enabled=True, opener=self.meta, clock=lambda: NOW)
                args.update(changes)
                with self.assertRaises(AudioUnavailable): IntakeAudioAuthority(**args)
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_opening_uses_exact_user_approved_v8_bytes_and_readonly_metadata(self):
        result = self.authority.resolve(versioned("MODE"), purpose="OPENING")
        self.assertEqual(result, descriptor())
        self.assertEqual(result["asset_sha256"], "66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f")
        self.assertEqual(result["asset_size"], 301235)
        sql, params = self.db.queries[0]
        self.assertEqual(params, (PHONE, result["asset_sha256"], result["asset_size"]))
        self.assertIn("state='READY'", sql)
        self.assertIn("interval '29 days'", sql)
        self.assertIn("updated_at<=clock_timestamp()", sql)
        self.assertEqual(self.db.closed, 1)
        request, timeout = self.meta.calls[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(request.full_url, f"https://graph.facebook.com/v27.0/{MEDIA}?phone_number_id={PHONE}")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, request.full_url)
        self.assertEqual(timeout, 5)
        self.assertEqual(self.meta.responses[0].read_limits, [MAX_METADATA_BYTES + 1])
        self.assertTrue(self.meta.responses[0].closed)
        self.assertEqual(len(self.meta.calls), 1)

    def test_all_question_recordings_remain_stage_specific_and_retry_exact(self):
        for stage in ("MODE", "MOTIVE", "VISIT", "EXAMS", "EXAM_KIND"):
            with self.subTest(stage=stage):
                self.select_media(stage)
                self.assertEqual(self.authority.resolve(versioned(stage)), descriptor(stage))
        self.select_media("RETRY")
        for stage in ("MODE", "MOTIVE", "REVIEW_MOTIVE", "VISIT", "REVIEW_VISIT", "EXAMS",
                      "REVIEW_EXAMS", "EXAM_KIND", "REVIEW_EXAM_KIND", "FINAL_REVIEW"):
            with self.subTest(stage=stage):
                self.assertEqual(self.authority.resolve(versioned(stage), purpose="RETRY"), descriptor("RETRY"))
        self.assertEqual(descriptor("RETRY")["asset_sha256"],
                         "73b51a99c87d795c519dcf486d7d851a18adf7d49fe0b5e3b3fff31bd752d973")

    def test_v1_text_mode_inactive_wrong_line_and_wrong_purpose_never_gain_audio(self):
        cases = [(snapshot(), "PROMPT"), (versioned(mode="text"), "PROMPT"),
                 (versioned(mode="text"), "RETRY"), (versioned("WAIT_USER"), "OPENING"),
                 (versioned("COMPLETE"), "PROMPT"), (versioned(), "OPENING"),
                 (versioned("MODE"), "opening"), (versioned("MODE"), True)]
        wrong_line = versioned("MODE"); wrong_line["phone_id"] = "1111122222333"
        cases.append((wrong_line, "OPENING"))
        for value, purpose in cases:
            with self.subTest(stage=value["state"]["stage"], purpose=purpose):
                with self.assertRaises(AudioUnavailable): self.authority.resolve(value, purpose)
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_review_and_exact_final_narration_are_required_before_any_io(self):
        with patch("scripts.v8_intake_audio.load_audio_release") as load, \
                patch("scripts.v8_review_audio.narrate_mp3") as synth:
            for stage in ("REVIEW_MOTIVE", "REVIEW_VISIT", "REVIEW_EXAMS", "REVIEW_EXAM_KIND", "FINAL_REVIEW"):
                with self.subTest(stage=stage):
                    with self.assertRaises(AudioUnavailable) as caught:
                        self.authority.resolve(versioned(stage))
                    self.assertEqual(caught.exception.status, APPROVED_NARRATION_REQUIRED)
            load.assert_not_called()
            synth.assert_not_called()
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_patient_session_narration_is_not_inferred_from_generic_recordings(self):
        for kind in ("resume", "offer", "patient_review", "patient_pending", "renew", "confirmed", "status"):
            with self.subTest(kind=kind), self.assertRaises(AudioUnavailable) as caught:
                self.authority.resolve_session(dict(audio_enabled=True, state={}), kind=kind)
            self.assertEqual(caught.exception.status, APPROVED_NARRATION_REQUIRED)
        for value, kind in ((dict(audio_enabled=True, state={}), "professional_review"),
                            (dict(audio_enabled=False, state={}), "resume")):
            with self.assertRaises(AudioUnavailable) as caught:
                self.authority.resolve_session(value, kind=kind)
            self.assertEqual(caught.exception.status, "V8_INTAKE_AUDIO_SNAPSHOT_INVALID")
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_readiness_distinguishes_verified_files_from_missing_natural_narration(self):
        with patch("scripts.v8_intake_audio.urllib.request.build_opener") as network:
            value = readiness(ROOT)
        network.assert_not_called()
        self.assertFalse(value["ready"])
        self.assertFalse(value["intake_ready"])
        self.assertEqual(value["status"], APPROVED_NARRATION_REQUIRED)
        self.assertEqual(len(value["static_assets_verified"]), 11)
        self.assertEqual(value["approved_narrations_verified"], [])
        self.assertEqual(len(value["missing_narrations"]), 41)
        self.assertEqual(sum(row["stage"] == "FINAL_REVIEW" for row in value["missing_narrations"]), 30)
        self.assertNotIn("COMPLETE", value["missing_stages"])
        self.assertEqual(len(value["session_kinds_without_narration"]), 7)
        self.assertNotIn("professional_review", value["session_kinds_without_narration"])

    def test_every_required_narration_matches_the_exact_current_canonical_prompt(self):
        for row in readiness(ROOT)["missing_narrations"]:
            with self.subTest(stage=row["stage"], choice=row.get("choice"), answers=row.get("answers")):
                value = versioned(row["stage"])
                if "choice" in row:
                    value["state"]["pending_choice"] = row["choice"]
                else:
                    value["state"]["answers"] = row["answers"]
                payload = build_message(value, digest_key=KEY, recipient=PATIENT)["payload"]
                self.assertEqual(row["text"], payload["interactive"]["body"]["text"])
                self.assertEqual(row["text_sha256"], hashlib.sha256(row["text"].encode()).hexdigest())

    def test_complete_intake_catalog_cannot_release_unapproved_session_voice(self):
        # Local fixtures demonstrate that finite intake coverage alone cannot
        # authorize variable dates/times or booking results. They are not real
        # recordings or voice approvals and never leave this temporary tree.
        cases = readiness(ROOT)["missing_narrations"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "docs", root / "docs")
            shutil.copytree(ROOT / "private_assets", root / "private_assets")
            approvals = []
            for index, case in enumerate(cases):
                data = b"ID3-local-narration-coverage-fixture-" + str(index).encode()
                file = f"private_assets/coverage_fixture_{index}.mp3.b64"
                (root / file).write_bytes(base64.b64encode(data))
                approvals.append(ApprovedNarration(case["stage"], case["text_sha256"],
                    hashlib.sha256(data).hexdigest(), len(data), file))
            with patch("scripts.v8_intake_audio.APPROVED_NARRATIONS", tuple(approvals)), \
                    patch("scripts.v8_intake_audio.urllib.request.build_opener") as network:
                value = readiness(root)
            network.assert_not_called()
        self.assertTrue(value["intake_ready"])
        self.assertFalse(value["ready"])
        self.assertEqual(value["status"], APPROVED_NARRATION_REQUIRED)
        self.assertEqual(len(value["approved_narrations_verified"]), 41)
        self.assertEqual(value["missing_narrations"], [])
        self.assertEqual(len(value["session_kinds_without_narration"]), 7)

    def test_pure_descriptor_validation_rejects_types_extra_fields_unapproved_stage_and_hash(self):
        cases = [None, [], {**descriptor(), "extra": "untrusted"}, descriptor(version=True),
                 descriptor(version=2), descriptor(stage="OPENING"), descriptor(stage="welcome"),
                 descriptor(asset_size=True), descriptor(asset_size="301235"), descriptor(asset_size=301236),
                 descriptor(asset_sha256="a" * 64), descriptor(asset_sha256=descriptor()["asset_sha256"].upper()),
                 descriptor(media_id=123456), descriptor(media_id="1234"), descriptor(media_id="123456/path"),
                 descriptor(expires_at="2026-11-20"), descriptor(expires_at="2026-11-20T12:00:00"),
                 descriptor(expires_at="2026-11-20T12:00:00+03:00"),
                 descriptor(expires_at="2026-99-20T12:00:00Z")]
        for index, value in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(AudioUnavailable):
                validate_descriptor(value)
        for value, purpose in ((descriptor("VISIT"), "PROMPT"), (descriptor("RETRY"), "PROMPT"),
                               (descriptor("MODE"), "RETRY")):
            with self.subTest(purpose=purpose), self.assertRaises(AudioUnavailable):
                validate_descriptor_for_snapshot(value, versioned("MOTIVE"), purpose=purpose)

    def test_hex_base64_and_decimal_sizes_preserve_the_exact_mp3(self):
        sha256, size = descriptor()["asset_sha256"], descriptor()["asset_size"]
        for mime in ("audio/mpeg", "audio/mp3"):
            for checksum in (sha256, sha256.upper(), base64.b64encode(bytes.fromhex(sha256)).decode()):
                for length in (size, str(size)):
                    self.meta.payload = metadata(mime_type=mime, sha256=checksum, file_size=length)
                    self.assertEqual(self.authority.resolve(versioned("MODE")), descriptor())

    def test_invalid_registry_denies_before_metadata_or_upload(self):
        cases = [None, registry_row(phone_id="1111122222333"), registry_row(asset_sha256="a" * 64),
                 registry_row(asset_size=301236), registry_row(asset_size="301235"),
                 registry_row(state="ATTEMPTED"), registry_row(state="REJECTED"),
                 registry_row(media_id="invalid/id"), registry_row(media_id=123456),
                 registry_row(updated_at=None), registry_row(updated_at=NOW.replace(tzinfo=None)),
                 registry_row(updated_at=NOW + timedelta(microseconds=1)),
                 registry_row(updated_at=NOW - timedelta(days=29))]
        for index, row in enumerate(cases):
            with self.subTest(index=index):
                self.db.row = row
                with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))
        self.assertEqual(self.meta.calls, [])

    def test_metadata_must_attest_exact_id_sha_size_product_and_mp3_mime(self):
        variants = [dict(id="1111122222333"), dict(id=int(MEDIA)), dict(messaging_product="other"),
                    dict(mime_type="audio/ogg"), dict(mime_type="audio/mpeg; codecs=mp3"),
                    dict(mime_type="image/png"), dict(sha256="a" * 64), dict(sha256="!" * 44),
                    dict(sha256=None), dict(file_size=301236), dict(file_size=301235.0),
                    dict(file_size=True), dict(file_size="0301235")]
        for changes in variants:
            with self.subTest(fields=tuple(changes)):
                self.meta.payload = metadata(**changes)
                with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))

    def test_bounded_metadata_json_rejects_duplicates_constants_and_non_objects(self):
        valid = json.dumps(metadata()).encode()
        for raw in (valid + b" " * MAX_METADATA_BYTES, b'{"id":"x","id":"y"}',
                    b"[]", b"null", b"{", b"NaN", b"Infinity"):
            with self.subTest(length=len(raw)):
                self.meta.raw = raw
                with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))
        self.meta.raw = valid + b" " * (MAX_METADATA_BYTES - len(valid))
        self.assertEqual(self.authority.resolve(versioned("MODE")), descriptor())

    def test_http_failures_or_redirects_never_read_body_retry_or_follow_download(self):
        for status in (True, 201, 301, 302, 303, 307, 308, 400, 401, 403, 429, 500):
            with self.subTest(status=status):
                self.meta.status = status
                before = len(self.meta.calls)
                with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))
                self.assertEqual(len(self.meta.calls), before + 1)
                self.assertEqual(self.meta.responses[-1].read_limits, [])
        self.meta.status, self.meta.url = 200, "https://another.invalid/metadata"
        with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))
        self.assertEqual(self.meta.responses[-1].read_limits, [])

    def test_default_opener_disallows_redirects(self):
        class Opener:
            def __init__(self, callback): self.open = callback
        authority = IntakeAudioAuthority(self.db.connect, TOKEN, PHONE, ROOT, True, clock=lambda: NOW)
        with patch("scripts.v8_intake_audio.urllib.request.build_opener", return_value=Opener(self.meta)) as build:
            self.assertEqual(authority.resolve(versioned("MODE")), descriptor())
        handler = build.call_args.args[0]
        self.assertIsInstance(handler, _NoRedirect)
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://another.invalid"))

    def test_no_exception_chain_or_output_can_disclose_config_or_provider_response(self):
        for target in (self.db, self.meta):
            for error in (RuntimeError(TOKEN + PHONE), HTTPError("https://private.invalid/" + TOKEN, 403, TOKEN, {}, None)):
                target.error = error
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    with self.assertRaises(AudioUnavailable) as caught:
                        self.authority.resolve(versioned("MODE"))
                self.assertIsNone(caught.exception.__context__)
                self.assertIsNone(caught.exception.__cause__)
                self.assertNotIn(TOKEN, str(caught.exception))
                self.assertNotIn(PHONE, str(caught.exception))
                self.assertEqual(out.getvalue() + err.getvalue(), "")
                target.error = None

    def test_disabled_authority_never_reads_or_claims_binding(self):
        authority = IntakeAudioAuthority(self.db.connect, TOKEN, PHONE, ROOT, False,
            opener=self.meta, clock=lambda: NOW)
        with patch("scripts.v8_intake_audio.load_audio_release") as load:
            with self.assertRaises(AudioUnavailable): authority.resolve(versioned("MODE"))
            with self.assertRaises(AudioUnavailable): authority.resolve_session(dict(audio_enabled=True, state={}), kind="resume")
            self.assertFalse(authority.verify(descriptor()))
            load.assert_not_called()
        self.assertFalse(authority.permits_binding(TOKEN, GRAPH_VERSION, PHONE))
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_verify_is_fresh_and_rejects_revocation_replacement_or_extended_registry_ttl(self):
        value = self.authority.resolve(versioned("MODE"))
        self.assertTrue(self.authority.verify(value))
        self.assertEqual((self.db.calls, len(self.meta.calls)), (2, 2))
        self.meta.payload = metadata(sha256="a" * 64)
        self.assertFalse(self.authority.verify(value))
        self.assertEqual((self.db.calls, len(self.meta.calls)), (3, 3))
        self.meta.payload = metadata()
        for row in (registry_row(state="REJECTED"), registry_row(media_id="1111122222333"),
                    registry_row(updated_at=UPDATED + timedelta(minutes=1))):
            self.db.row = row
            self.assertFalse(self.authority.verify(value))
        self.assertEqual(len(self.meta.calls), 3)

    def test_expired_forged_or_wrong_stage_descriptor_never_gets_metadata(self):
        for value in (descriptor(expires_at=iso(NOW)), descriptor(version=True),
                      descriptor(asset_sha256="a" * 64), descriptor(stage="MOTIVE")):
            self.assertFalse(self.authority.verify(value))
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_deadline_boundary_and_clock_rollback_fail_closed(self):
        self.db.row = registry_row(updated_at=NOW - timedelta(days=29) + timedelta(microseconds=1))
        self.assertEqual(self.authority.resolve(versioned("MODE"))["expires_at"], iso(NOW + timedelta(microseconds=1)))
        self.db.row = registry_row()
        for finish in (UPDATED + timedelta(days=29), NOW - timedelta(seconds=1)):
            self.now = NOW
            self.meta.on_open = lambda: setattr(self, "now", finish)
            with self.assertRaises(AudioUnavailable): self.authority.resolve(versioned("MODE"))

    def test_local_changed_missing_or_unpinned_release_fails_before_registry(self):
        for issue in ("changed", "missing", "manifest", "symlink"):
            with self.subTest(issue=issue), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                shutil.copytree(ROOT / "docs", root / "docs")
                shutil.copytree(ROOT / "private_assets", root / "private_assets")
                source = root / "private_assets/v8_opening_20261118.mp3.b64"
                if issue == "changed":
                    source.write_bytes(b"eA==")
                elif issue == "missing":
                    source.unlink()
                elif issue == "manifest":
                    manifest = root / "docs/V8_AUDIO_RECORDED_RELEASE.json"
                    manifest.write_bytes(manifest.read_bytes() + b"\n")
                else:
                    source.unlink()
                    source.symlink_to(ROOT / "private_assets/v8_opening_20261118.mp3.b64")
                authority = IntakeAudioAuthority(self.db.connect, TOKEN, PHONE, root, True,
                    opener=self.meta, clock=lambda: NOW)
                with self.assertRaises(AudioUnavailable) as caught:
                    authority.resolve(versioned("MODE"))
                self.assertEqual(caught.exception.status, "V8_INTAKE_AUDIO_ASSET_UNAVAILABLE")
                self.assertFalse(authority.verify(descriptor()))
                self.assertFalse(readiness(root)["ready"])
        self.assertEqual(self.db.calls, 0)
        self.assertEqual(self.meta.calls, [])

    def test_optional_approved_manifest_binds_exact_review_text_and_bytes_in_replay(self):
        # These are fabricated LOCAL test approvals, never written to production.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "private_assets").mkdir()
            approvals, descriptors = [], []
            for choice in ("1", "2"):
                value = versioned("REVIEW_MOTIVE")
                value["state"]["pending_choice"] = choice
                body = build_message(value, digest_key=KEY, recipient=PATIENT)["payload"]["interactive"]["body"]["text"]
                data = b"ID3-mocked-natural-voice-fixture-" + choice.encode()
                sha256 = hashlib.sha256(data).hexdigest()
                file = "private_assets/approved_test_" + choice + ".mp3.b64"
                (root / file).write_bytes(base64.b64encode(data))
                approvals.append(ApprovedNarration("REVIEW_MOTIVE", hashlib.sha256(body.encode()).hexdigest(),
                                                   sha256, len(data), file))
                descriptors.append(descriptor(stage="MODE", **dict(asset_sha256=sha256, asset_size=len(data))))
                descriptors[-1]["stage"] = "REVIEW_MOTIVE"
            authority = IntakeAudioAuthority(self.db.connect, TOKEN, PHONE, root, True,
                opener=self.meta, clock=lambda: NOW)
            with patch("scripts.v8_intake_audio.APPROVED_NARRATIONS", tuple(approvals)):
                wanted = descriptors[0]
                self.db.row = registry_row(asset_sha256=wanted["asset_sha256"], asset_size=wanted["asset_size"])
                self.meta.payload = metadata(sha256=wanted["asset_sha256"], file_size=wanted["asset_size"])
                self.assertEqual(authority.resolve(versioned("REVIEW_MOTIVE")), wanted)
                self.assertTrue(authority.verify(wanted))
                self.assertEqual(validate_descriptor_for_snapshot(wanted, versioned("REVIEW_MOTIVE")), wanted)
                self.assertEqual(validate_descriptor(descriptors[1]), descriptors[1])
                with self.assertRaises(AudioUnavailable):
                    validate_descriptor_for_snapshot(descriptors[1], versioned("REVIEW_MOTIVE"))
                third = versioned("REVIEW_MOTIVE"); third["state"]["pending_choice"] = "3"
                before = self.db.calls
                with self.assertRaises(AudioUnavailable) as caught: authority.resolve(third)
                self.assertEqual(caught.exception.status, APPROVED_NARRATION_REQUIRED)
                self.assertEqual(self.db.calls, before)
                (root / approvals[0].file).write_bytes(base64.b64encode(b"changed"))
                self.assertFalse(authority.verify(wanted))
            with self.assertRaises(AudioUnavailable): validate_descriptor(wanted)


if __name__ == "__main__":
    unittest.main()
