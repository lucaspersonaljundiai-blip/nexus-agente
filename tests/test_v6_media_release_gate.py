"""Synthetic V6 media release checks. No Meta, patient or actual sends."""
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from nexus_integrado.nexus_adaptacao import nia_audio
from scripts import v6_media_release_gate as gate


class V6MediaReleaseGateTests(unittest.TestCase):
    def test_current_valid_manifest_is_not_delivery_approval(self):
        cat = nia_audio.approved_catalog()
        self.assertEqual(len(tuple(cat.clip(i) for i in range(1, 31))), 30)
        self.assertFalse(gate.audio_clip_metadata_released(1))
        self.assertFalse(gate.audio_clip_metadata_released(2))
        self.assertEqual(gate.media_release_state(), {
            "audio_welcome_content_released": False,
            "image_meta_media_id_verified": False,
            "media_delivery_proven": False,
        })

    def test_wrong_clip_and_boolean_are_denied(self):
        for value in (None, "1", True, 0, 31, -1):
            self.assertFalse(gate.audio_clip_metadata_released(value))

    def test_content_changes_require_new_pinned_sha_and_review(self):
        original = gate._CATALOG.read_bytes()
        data = json.loads(original)
        data["status"] = "DELIVERY_REVIEWED_V1"
        data["activated"] = True
        data["clips"][0]["delivery_enabled"] = True
        data["clips"][0]["listening_reviewed"] = True
        data["clips"][0]["transcript_verified"] = True
        edited = json.dumps(data, ensure_ascii=False).encode("utf-8")
        # A local edit without a separately reviewed new pin is NOT a grant.
        with patch.object(gate, "_CATALOG",
                          SimpleNamespace(read_bytes=lambda: edited)):
            self.assertFalse(gate.audio_clip_metadata_released(1))
            # Synthetic positive path proves field checks; neither this
            # mock nor metadata makes a real delivery/Meta credential.
            digest = hashlib.sha256(edited).hexdigest()
            with patch.object(nia_audio, "CATALOG_SHA256", digest):
                self.assertTrue(gate.audio_clip_metadata_released(1))
                self.assertFalse(gate.audio_clip_metadata_released(2))
                data["clips"][0]["transcript_verified"] = False
                unverified = json.dumps(data, ensure_ascii=False).encode()
                # Even if every other field is manually approved and the
                # synthetic manifest repinned, missing transcript review
                # must keep media blocked.
                with patch.object(gate, "_CATALOG",
                                  SimpleNamespace(read_bytes=lambda: unverified)):
                    with patch.object(
                            nia_audio, "CATALOG_SHA256",
                            hashlib.sha256(unverified).hexdigest()):
                        self.assertFalse(gate.audio_clip_metadata_released(1))
                data["clips"][0]["transcript_verified"] = True
                data["clips"][0]["listening_reviewed"] = False
                unreviewed = json.dumps(data, ensure_ascii=False).encode()
                with patch.object(gate, "_CATALOG",
                                  SimpleNamespace(read_bytes=lambda: unreviewed)):
                    with patch.object(
                            nia_audio, "CATALOG_SHA256",
                            hashlib.sha256(unreviewed).hexdigest()):
                        self.assertFalse(gate.audio_clip_metadata_released(1))

    def test_corrupt_or_duplicated_manifest_fields_fail_closed(self):
        raw = gate._CATALOG.read_bytes()
        with patch.object(gate, "_CATALOG",
                          SimpleNamespace(read_bytes=lambda: raw + b"\nX")):
            self.assertFalse(gate.audio_clip_metadata_released(1))
        bad = raw.replace(b'"clip_count": 30', b'"clip_count": 30, "clip_count": 30', 1)
        with patch.object(gate, "_CATALOG",
                          SimpleNamespace(read_bytes=lambda: bad)):
            with patch.object(nia_audio, "CATALOG_SHA256",
                              hashlib.sha256(bad).hexdigest()):
                self.assertFalse(gate.audio_clip_metadata_released(1))


if __name__ == "__main__":
    unittest.main()
