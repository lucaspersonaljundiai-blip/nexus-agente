"""V6 inherits approved NIA media and human-readable Brasilia slot UX.

Offline only: proves shipped assets and formatting, not Meta delivery.
The wider NEXUS shard suite covers confirmation and sender idempotency.
"""
import base64
import hashlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nexus_adaptacao import nia_audio, nia_welcome_image
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu


class V6ThreePointsInheritance(unittest.TestCase):
    def test_all_30_original_nia_recordings_remain_in_pinned_catalog(self):
        catalog = nia_audio.approved_catalog()
        clips = [catalog.clip(i) for i in range(1, 31)]
        self.assertEqual(len(clips), 30)
        self.assertEqual(len({clip.clip_id for clip in clips}), 30)
        self.assertTrue(all(clip.size > 0 and len(clip.sha256) == 64 for clip in clips))

    def test_approved_welcome_image_bytes_are_packaged_unchanged(self):
        parts = [ROOT / "private_assets" /
                 ("nia_welcome_image_20261114.b64.part%02d" % n)
                 for n in range(1, 33)]
        encoded = b"".join(part.read_bytes().strip() for part in parts)
        image = base64.b64decode(encoded, validate=True)
        self.assertEqual(len(image), nia_welcome_image.SIZE)
        self.assertEqual(hashlib.sha256(image).hexdigest(),
                         nia_welcome_image.SHA256)

    def test_v6_whatsapp_shows_human_brasilia_time_not_machine_timestamp(self):
        now = datetime(2026, 11, 15, 17, tzinfo=timezone.utc)
        offer = V6Offer(
            "nia-v6-test-001", "test-clinic", "a" * 64, "offer-001",
            now + timedelta(minutes=5),
            (("slot-1", "2026-11-15T11:30:00+00:00"),
             ("slot-2", "2026-11-16T01:30:00+00:00")),
        )
        menu = build_v6_slot_menu(offer, digest_key=b"v6-test-only-" + b"k" * 32)
        self.assertEqual(menu["kind"], "button")
        self.assertEqual([x["title"] for x in menu["buttons"]],
                         ["15/11 às 08:30", "15/11 às 22:30"])
        self.assertTrue(all("T" not in x["title"] and "Z" not in x["title"]
                            and "+00:00" not in x["title"] for x in menu["buttons"]))
        self.assertFalse(menu["booking_performed"])
        self.assertFalse(menu["send_performed"])


if __name__ == "__main__":
    unittest.main()
