"""V6 media release gate for the recorded NIA audio catalog.

The existing approved_catalog() verifies a pinned manifest SHA, not whether
someone listened to a clip or approved delivery. Those are DISTINCT gates.
This module never sends media, creates a Meta media ID, reads a patient, or
treats a local file as proof that WhatsApp accepted/delivered it.

A later private sender must also validate the exact audio file bytes,
recipient consent, the active test run, its isolated media registry and a
durable single-attempt Meta outbox. Passing this gate alone never sends.
"""
import hashlib
import json
from pathlib import Path

from nexus_integrado.nexus_adaptacao import nia_audio

_CATALOG = Path(nia_audio.__file__).with_name("nia_audio_catalog_v1.json")


def _no_duplicates(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Duplicate catalog field")
        values[key] = value
    return values


def audio_clip_metadata_released(clip_number):
    """Strict V6 precondition; false for all current unreviewed 30 clips."""
    try:
        # This checks the ORIGINAL owner-pinned catalog, not caller JSON.
        if type(clip_number) is not int or not 1 <= clip_number <= 30:
            return False
        raw = _CATALOG.read_bytes()
        if hashlib.sha256(raw).hexdigest() != nia_audio.CATALOG_SHA256:
            return False
        catalog = nia_audio.Catalog(
            raw, expected_sha256=nia_audio.CATALOG_SHA256)
        clip = catalog.clip(clip_number)
        doc = json.loads(raw, object_pairs_hook=_no_duplicates)
        records = doc.get("clips")
        if (doc.get("status") != "DELIVERY_REVIEWED_V1"
                or doc.get("activated") is not True
                or type(records) is not list or len(records) != 30):
            return False
        matched = [x for x in records
                   if type(x) is dict and x.get("number") == clip_number]
        if len(matched) != 1:
            return False
        meta = matched[0]
        return (meta.get("clip_id") == clip.clip_id
                and meta.get("sha256") == clip.sha256
                and meta.get("delivery_enabled") is True
                and meta.get("listening_reviewed") is True
                # Do not release an audio file whose wording has not been
                # checked against the patient-facing text. Manifest SHA
                # pinning proves bytes, not semantic equivalence.
                and meta.get("transcript_verified") is True
                and clip.mode == "audio_and_text_when_authorized")
    except Exception:
        return False


def media_release_state():
    """Unprivileged status only. Neither probe nor local bytes prove delivery."""
    return {
        "audio_welcome_content_released": audio_clip_metadata_released(1),
        "image_meta_media_id_verified": False,
        "media_delivery_proven": False,
    }
