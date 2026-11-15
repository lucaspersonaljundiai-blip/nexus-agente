"""Standalone V6 regression for shipped NIA media and human-facing slot times.

These checks do not claim Meta/Google delivery, deploy, or OAuth readiness.
"""
import base64
import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_integrado.nexus_adaptacao.nia_audio import approved_catalog
from nexus_integrado.nexus_adaptacao import nia_welcome_image
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu

ROOT = Path(__file__).resolve().parents[1]


class V6MediaAndBrasiliaTests(unittest.TestCase):
    def test_30_approved_audio_clips_in_pinned_catalog(self):
        catalog = approved_catalog()
        clips = tuple(catalog.clip(i) for i in range(1, 31))
        self.assertEqual(len(clips), 30)
        self.assertEqual(len({clip.clip_id for clip in clips}), 30)
        self.assertTrue(all(clip.size > 0 and len(clip.sha256) == 64 for clip in clips))

    def test_approved_welcome_image_bytes_are_present(self):
        encoded = b"".join(
            (ROOT / "private_assets" /
             ("nia_welcome_image_20261114.b64.part%02d" % i)).read_bytes().strip()
            for i in range(1, 33))
        raw = base64.b64decode(encoded, validate=True)
        self.assertEqual(len(raw), nia_welcome_image.SIZE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), nia_welcome_image.SHA256)

    def test_whatsapp_title_is_for_humans_in_brasilia_timezone(self):
        now = datetime(2026, 11, 15, 17, tzinfo=timezone.utc)
        offer = V6Offer(
            "nia-v6-test-001", "test-clinic", "a" * 64, "offer-001",
            now + timedelta(minutes=5),
            (("slot-1", "2026-11-15T11:30:00+00:00"),
             ("slot-2", "2026-11-16T01:30:00+00:00")))
        menu = build_v6_slot_menu(offer, digest_key=b"test-v6-digest-" + b"k" * 32)
        self.assertEqual([item["title"] for item in menu["buttons"]],
                         ["15/11 às 08:30", "15/11 às 22:30"])
        self.assertFalse(menu["booking_performed"])
        self.assertFalse(menu["send_performed"])


if __name__ == "__main__":
    unittest.main()
