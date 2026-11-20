"""Read-only authority for approved audio in the versioned V8 intake.

The constructor, binding comparison and descriptor validator are pure. Resolve
and verify re-read pinned local bytes, the existing READY media registry and
the exact Meta metadata endpoint. They never synthesize, upload, download from
Meta, send, refresh a registration, follow redirects or retry.

The two user-supplied V8 recordings remain byte-for-byte intact. The legacy
review synthesizer is deliberately not an approval source. Dynamic narration
can be enabled only by adding an explicitly reviewed, code-pinned entry for
the exact prompt text to APPROVED_NARRATIONS. That manifest is currently empty.
The owner must separately seal the descriptor with the exact prompt snapshot;
a media descriptor alone does not grant SEND or a state transition.
"""
from __future__ import annotations

import base64
from contextlib import closing
from dataclasses import dataclass
import hashlib
import hmac
import itertools
import json
from pathlib import Path
import re
import urllib.request
from urllib.parse import urlencode

from .v6_exclusive_meta_line import PHONE
from .v6_intake_sequence import QUESTIONS
from .v7_conversation import review_text
from .v7_reviewed_media import ReviewedAsset, load_audio_release
from .v8_intake_protocol import _snapshot, _summary, audio_enabled, protocol_version
from .v8_session_image import (
    GRAPH_VERSION, MAX_METADATA_BYTES, REGISTRY_LIFETIME, _NoRedirect,
    _descriptor_time, _invalid_constant, _iso, _unique, _utc, utcnow,
)


# The release loaders independently pin both JSON manifests and file bytes.
# These pins also let historical descriptors be checked without filesystem I/O.
STATIC_AUDIO_ASSETS = {
    "MODE": ("welcome", "66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f", 301235),
    "MOTIVE": ("motive", "c52665e448db810799dce25d56af5bf2cd2b41e17d2241d8a4bf5886c1589779", 71879),
    "VISIT": ("visit", "ba30824e9b0249d041aa05b5967c30709a11dc9e2e91c59dffb4e0b6fd1a44b4", 90420),
    "EXAMS": ("exams", "5f654e29a4c54fdec2d685f5339758d66d89c34196a3f916a70cb74cf9770546", 44771),
    "EXAM_KIND": ("exam_kind", "0494d65054b441f8e8fd21c5fe4d96af89db44c2deb513b0a2b911d4defbfb84", 14171),
    "RETRY": ("voice_retry", "73b51a99c87d795c519dcf486d7d851a18adf7d49fe0b5e3b3fff31bd752d973", 88692),
}
_REVIEW_STAGES = frozenset("REVIEW_" + name.upper() for name in QUESTIONS)
_NARRATED_STAGES = _REVIEW_STAGES | {"FINAL_REVIEW"}
_PROMPT_STAGES = (frozenset(STATIC_AUDIO_ASSETS) - {"RETRY"}) | _NARRATED_STAGES
_SESSION_KINDS = frozenset({"resume", "offer", "patient_review", "patient_pending",
                            "renew", "confirmed", "status"})
_MEDIA_ID = re.compile(r"[0-9]{5,40}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_FILENAME = re.compile(r"private_assets/[A-Za-z0-9][A-Za-z0-9_.-]{0,199}\.mp3\.b64\Z")
_DESCRIPTOR_FIELDS = {"version", "stage", "asset_sha256", "asset_size", "media_id", "expires_at"}
_MAX_ASSET_BYTES = 1_500_000
APPROVED_NARRATION_REQUIRED = "APPROVED_NARRATION_REQUIRED"
_STATUSES = frozenset({
    "V8_INTAKE_AUDIO_UNAVAILABLE", "V8_INTAKE_AUDIO_CONFIG_INVALID",
    "V8_INTAKE_AUDIO_DISABLED", "V8_INTAKE_AUDIO_SNAPSHOT_INVALID",
    "V8_INTAKE_AUDIO_PRESENTATION_INVALID", "V8_INTAKE_AUDIO_ASSET_UNAVAILABLE",
    "V8_INTAKE_AUDIO_REGISTRY_UNAVAILABLE", "V8_INTAKE_AUDIO_METADATA_UNAVAILABLE",
    "V8_INTAKE_AUDIO_EXPIRED", "V8_INTAKE_AUDIO_PRESENTATION_CHANGED",
    APPROVED_NARRATION_REQUIRED,
})


@dataclass(frozen=True, repr=False)
class ApprovedNarration:
    """Code-reviewed approval of natural narration for one exact UTF-8 text.

    Adding entries requires actual voice approval; neither a TTS result nor a
    READY database row creates this approval. No runtime manifest is trusted.
    """

    stage: str
    text_sha256: str
    asset_sha256: str
    asset_size: int
    file: str


APPROVED_NARRATIONS: tuple[ApprovedNarration, ...] = ()


class AudioUnavailable(PermissionError):
    """Fixed categories only, without provider bodies or private config."""

    def __init__(self, status="V8_INTAKE_AUDIO_UNAVAILABLE"):
        self.status = status if type(status) is str and status in _STATUSES else "V8_INTAKE_AUDIO_UNAVAILABLE"
        super().__init__(self.status)


def _narration_manifest():
    if type(APPROVED_NARRATIONS) is not tuple:
        raise ValueError()
    seen = set()
    for row in APPROVED_NARRATIONS:
        if (type(row) is not ApprovedNarration or type(row.stage) is not str
                or row.stage not in _NARRATED_STAGES
                or type(row.text_sha256) is not str or not _SHA256.fullmatch(row.text_sha256)
                or type(row.asset_sha256) is not str or not _SHA256.fullmatch(row.asset_sha256)
                or type(row.asset_size) is not int or not 0 < row.asset_size < _MAX_ASSET_BYTES
                or type(row.file) is not str or not _FILENAME.fullmatch(row.file)
                or (row.stage, row.text_sha256) in seen):
            raise ValueError()
        seen.add((row.stage, row.text_sha256))
    return APPROVED_NARRATIONS


def _approved_descriptor_asset(stage, sha256, size):
    if stage in STATIC_AUDIO_ASSETS:
        _, expected_sha, expected_size = STATIC_AUDIO_ASSETS[stage]
        return sha256 == expected_sha and size == expected_size
    return any(row.stage == stage and row.asset_sha256 == sha256 and row.asset_size == size
               for row in _narration_manifest())


def validate_descriptor(descriptor):
    """Canonical exact descriptor; pure and intentionally independent of TTL.

    Expired descriptors remain verifiable as historical evidence. Current use
    still needs verify(), plus the owner's fresh prompt/window authorization.
    """
    status = "V8_INTAKE_AUDIO_PRESENTATION_INVALID"
    try:
        if (type(descriptor) is not dict or set(descriptor) != _DESCRIPTOR_FIELDS
                or type(descriptor["version"]) is not int or descriptor["version"] != 1
                or type(descriptor["stage"]) is not str
                or descriptor["stage"] not in _PROMPT_STAGES | {"RETRY"}
                or type(descriptor["asset_sha256"]) is not str
                or not _SHA256.fullmatch(descriptor["asset_sha256"])
                or type(descriptor["asset_size"]) is not int
                or not 0 < descriptor["asset_size"] < _MAX_ASSET_BYTES
                or type(descriptor["media_id"]) is not str
                or not _MEDIA_ID.fullmatch(descriptor["media_id"])):
            raise ValueError()
        expiry = _descriptor_time(descriptor["expires_at"])
        stage = descriptor["stage"]
        if not _approved_descriptor_asset(stage, descriptor["asset_sha256"], descriptor["asset_size"]):
            if stage in _NARRATED_STAGES and not any(row.stage == stage for row in _narration_manifest()):
                status = APPROVED_NARRATION_REQUIRED
            raise ValueError()
        return dict(version=1, stage=stage, asset_sha256=descriptor["asset_sha256"],
                    asset_size=descriptor["asset_size"], media_id=descriptor["media_id"],
                    expires_at=_iso(expiry))
    except Exception:
        pass
    raise AudioUnavailable(status)


validate_audio_presentation = validate_descriptor


def _narration_text(state):
    stage = state["stage"]
    if stage in _REVIEW_STAGES:
        return review_text("review_" + stage.removeprefix("REVIEW_").lower(), state["pending_choice"])
    if stage == "FINAL_REVIEW":
        return ("Confira as respostas deste novo teste:\n\nFormato: Áudio\n" + _summary(state["answers"])
                + "\n\nConfirma este resumo para consultar horários? A consulta só será "
                  "confirmada depois da escolha do horário e da aprovação do profissional.")
    raise ValueError()


def _selection(snapshot, purpose):
    try:
        if type(purpose) is not str or purpose not in ("PROMPT", "OPENING", "RETRY"):
            raise ValueError()
        base = _snapshot(snapshot)
        state, stage = base["state"], base["state"]["stage"]
        if protocol_version(state) != 2 or stage not in _PROMPT_STAGES:
            raise ValueError()
        if purpose == "OPENING":
            if stage != "MODE":
                raise ValueError()
            return "MODE", None
        if stage != "MODE" and not audio_enabled(state):
            raise ValueError()
        if purpose == "RETRY":
            return "RETRY", None
        if stage in STATIC_AUDIO_ASSETS:
            return stage, None
        text_sha256 = hashlib.sha256(_narration_text(state).encode("utf-8")).hexdigest()
        rows = [row for row in _narration_manifest()
                if row.stage == stage and row.text_sha256 == text_sha256]
        if len(rows) == 1:
            return stage, rows[0]
    except Exception:
        raise AudioUnavailable("V8_INTAKE_AUDIO_SNAPSHOT_INVALID") from None
    raise AudioUnavailable(APPROVED_NARRATION_REQUIRED)


def validate_descriptor_for_snapshot(descriptor, snapshot, *, purpose="PROMPT"):
    """Pure historical check including the exact pending answer/summary text."""
    status = "V8_INTAKE_AUDIO_PRESENTATION_INVALID"
    try:
        value = validate_descriptor(descriptor)
        stage, approval = _selection(snapshot, purpose)
        if approval is None:
            _, sha256, size = STATIC_AUDIO_ASSETS[stage]
        else:
            sha256, size = approval.asset_sha256, approval.asset_size
        if (value["stage"] == stage and value["asset_sha256"] == sha256
                and value["asset_size"] == size):
            return value
    except AudioUnavailable as error:
        status = error.status
    except Exception:
        pass
    raise AudioUnavailable(status)


def _load_static(root):
    assets = load_audio_release(root, v8=True)
    for recording, sha256, size in STATIC_AUDIO_ASSETS.values():
        asset = assets[recording]
        if (type(asset) is not ReviewedAsset or asset.stage != recording or asset.kind != "audio"
                or asset.sha256 != sha256 or type(asset.data) is not bytes
                or len(asset.data) != size or hashlib.sha256(asset.data).hexdigest() != sha256):
            raise ValueError()
    return assets


def _load_narration(root, approval):
    root = Path(root).resolve(strict=True)
    source = root / approval.file
    if (source.is_symlink() or source.resolve(strict=True).parent != root / "private_assets"
            or source.stat().st_size > 2 * _MAX_ASSET_BYTES):
        raise ValueError()
    data = base64.b64decode(b"".join(source.read_bytes().split()), validate=True)
    if len(data) != approval.asset_size or hashlib.sha256(data).hexdigest() != approval.asset_sha256:
        raise ValueError()
    return ReviewedAsset(approval.stage, "audio", approval.asset_sha256, data)


def _narration_cases():
    for field, (_, choices) in QUESTIONS.items():
        for choice in map(str, range(1, len(choices) + 1)):
            state = dict(stage="REVIEW_" + field.upper(), pending_choice=choice)
            yield dict(stage=state["stage"], choice=choice), _narration_text(state)
    for motive, visit, exams in itertools.product(*(QUESTIONS[field][1] for field in ("motive", "visit", "exams"))):
        for exam_kind in QUESTIONS["exam_kind"][1] if exams == "sim" else (None,):
            answers = dict(motive=motive, visit=visit, exams=exams)
            if exam_kind is not None:
                answers["exam_kind"] = exam_kind
            state = dict(stage="FINAL_REVIEW", answers=answers)
            yield dict(stage="FINAL_REVIEW", answers=answers), _narration_text(state)


def readiness(root):
    """Local release coverage only; does not claim Meta delivery or voice QA.

    Missing cases identify the exact required text so an approved recording can
    be supplied without inventing or substituting a synthetic voice.
    """
    result = dict(version=1, ready=False, intake_ready=False,
                  status="V8_INTAKE_AUDIO_ASSET_UNAVAILABLE",
                  static_assets_verified=[], approved_narrations_verified=[],
                  missing_narrations=[], missing_stages=[],
                  session_kinds_without_narration=sorted(_SESSION_KINDS))
    try:
        assets = _load_static(root)
        result["static_assets_verified"] = [dict(recording=recording, asset_sha256=asset.sha256,
                                                 asset_size=len(asset.data))
                                            for recording, asset in sorted(assets.items())]
        approvals = _narration_manifest()
        for row in approvals:
            _load_narration(root, row)
            result["approved_narrations_verified"].append(dict(
                stage=row.stage, text_sha256=row.text_sha256,
                asset_sha256=row.asset_sha256, asset_size=row.asset_size))
        for case, body in _narration_cases():
            sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
            if not any(row.stage == case["stage"] and row.text_sha256 == sha256 for row in approvals):
                result["missing_narrations"].append({**case, "text_sha256": sha256, "text": body})
        result["missing_stages"] = sorted({case["stage"] for case in result["missing_narrations"]})
        result["intake_ready"] = not result["missing_narrations"]
        result["ready"] = result["intake_ready"] and not result["session_kinds_without_narration"]
        result["status"] = "READY" if result["ready"] else APPROVED_NARRATION_REQUIRED
    except Exception:
        pass
    return result


def _approved_hash(value, sha256):
    if type(value) is not str:
        return False
    try:
        if re.fullmatch(r"[0-9a-fA-F]{64}", value):
            digest = bytes.fromhex(value)
        elif len(value) == 44:
            digest = base64.b64decode(value, validate=True)
            if base64.b64encode(digest).decode("ascii") != value:
                return False
        else:
            return False
        return hmac.compare_digest(digest, bytes.fromhex(sha256))
    except (ValueError, UnicodeError):
        return False


def _approved_size(value, size):
    return type(value) is int and value == size or type(value) is str and value == str(size)


class IntakeAudioAuthority:
    def __init__(self, connect, access_token, phone_id, root, enabled, opener=None, clock=utcnow):
        if (not callable(connect) or type(access_token) is not str
                or not 32 <= len(access_token) <= 8192
                or any(not 33 <= ord(char) <= 126 for char in access_token)
                or type(phone_id) is not str or phone_id != PHONE
                or not isinstance(root, (str, Path)) or not str(root) or "\0" in str(root)
                or type(enabled) is not bool or not callable(clock)
                or opener is not None and not callable(opener)):
            raise AudioUnavailable("V8_INTAKE_AUDIO_CONFIG_INVALID")
        self._connect, self._token, self._phone = connect, access_token, phone_id
        self._root, self._enabled, self._opener, self._clock = Path(root), enabled, opener, clock

    def __repr__(self):
        return "IntakeAudioAuthority(<private configuration>)"

    def permits_binding(self, access_token, graph_version, phone_id):
        """Pure transport scope comparison; never grants SEND by itself."""
        return (self._enabled is True and type(access_token) is str
                and type(graph_version) is str and graph_version == GRAPH_VERSION
                and type(phone_id) is str and phone_id == self._phone
                and access_token.isascii() and hmac.compare_digest(access_token, self._token))

    def _registry(self, stage, sha256, size, now):
        with closing(self._connect()) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT phone_id,asset_sha256,asset_size,state,media_id,updated_at "
                "FROM nexus_v7_test.media_assets "
                "WHERE phone_id=%s AND asset_sha256=%s AND asset_size=%s AND state='READY' "
                "AND updated_at>clock_timestamp()-interval '29 days' "
                "AND updated_at<=clock_timestamp()",
                (self._phone, sha256, size),
            )
            row = cur.fetchone()
        if (type(row) not in (tuple, list) or len(row) != 6
                or row[0] != self._phone or row[1] != sha256
                or type(row[2]) is not int or row[2] != size or row[3] != "READY"
                or type(row[4]) is not str or not _MEDIA_ID.fullmatch(row[4])):
            raise AudioUnavailable("V8_INTAKE_AUDIO_REGISTRY_UNAVAILABLE")
        updated = _utc(row[5])
        expiry = updated + REGISTRY_LIFETIME
        if not updated <= now < expiry:
            raise AudioUnavailable("V8_INTAKE_AUDIO_EXPIRED")
        return dict(version=1, stage=stage, asset_sha256=sha256, asset_size=size,
                    media_id=row[4], expires_at=_iso(expiry))

    def _metadata(self, media_id, sha256, size):
        url = "https://graph.facebook.com/" + GRAPH_VERSION + "/" + media_id + "?" + urlencode({"phone_number_id": self._phone})
        request = urllib.request.Request(url, method="GET", headers={
            "Authorization": "Bearer " + self._token, "Accept": "application/json",
        })
        open_url = self._opener or urllib.request.build_opener(_NoRedirect()).open
        with open_url(request, timeout=5) as response:
            if type(response.status) is not int or response.status != 200 or response.geturl() != url:
                raise AudioUnavailable("V8_INTAKE_AUDIO_METADATA_UNAVAILABLE")
            raw = response.read(MAX_METADATA_BYTES + 1)
            if type(raw) is not bytes or len(raw) > MAX_METADATA_BYTES:
                raise AudioUnavailable("V8_INTAKE_AUDIO_METADATA_UNAVAILABLE")
            item = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)
        if (type(item) is not dict or type(item.get("id")) is not str or item["id"] != media_id
                or item.get("messaging_product") != "whatsapp"
                or item.get("mime_type") not in ("audio/mpeg", "audio/mp3")
                or not _approved_hash(item.get("sha256"), sha256)
                or not _approved_size(item.get("file_size"), size)):
            raise AudioUnavailable("V8_INTAKE_AUDIO_METADATA_UNAVAILABLE")

    def _attest(self, stage, asset, expected=None):
        before = _utc(self._clock())
        if expected is not None and before >= _descriptor_time(expected["expires_at"]):
            raise AudioUnavailable("V8_INTAKE_AUDIO_EXPIRED")
        descriptor = self._registry(stage, asset.sha256, len(asset.data), before)
        if expected is not None and descriptor != expected:
            raise AudioUnavailable("V8_INTAKE_AUDIO_PRESENTATION_CHANGED")
        self._metadata(descriptor["media_id"], asset.sha256, len(asset.data))
        after = _utc(self._clock())
        if not before <= after < _descriptor_time(descriptor["expires_at"]):
            raise AudioUnavailable("V8_INTAKE_AUDIO_EXPIRED")
        return descriptor

    def resolve(self, snapshot, purpose="PROMPT"):
        """Select the exact approved recording, then freshly attest its media ID."""
        status = "V8_INTAKE_AUDIO_UNAVAILABLE"
        try:
            if self._enabled is not True:
                raise AudioUnavailable("V8_INTAKE_AUDIO_DISABLED")
            stage, approval = _selection(snapshot, purpose)
            status = "V8_INTAKE_AUDIO_ASSET_UNAVAILABLE"
            if approval is None:
                asset = _load_static(self._root)[STATIC_AUDIO_ASSETS[stage][0]]
            else:
                asset = _load_narration(self._root, approval)
            status = "V8_INTAKE_AUDIO_UNAVAILABLE"
            return self._attest(stage, asset)
        except AudioUnavailable as error:
            status = error.status
        except Exception:
            pass
        raise AudioUnavailable(status)

    def verify(self, descriptor):
        """Recheck bytes, current registry and GET without extending the deadline."""
        try:
            if self._enabled is not True:
                return False
            expected = validate_descriptor(descriptor)
            stage = expected["stage"]
            if stage in STATIC_AUDIO_ASSETS:
                asset = _load_static(self._root)[STATIC_AUDIO_ASSETS[stage][0]]
            else:
                rows = [row for row in _narration_manifest() if row.stage == stage
                        and row.asset_sha256 == expected["asset_sha256"]
                        and row.asset_size == expected["asset_size"]]
                if not rows:
                    return False
                asset = _load_narration(self._root, rows[0])
            return self._attest(stage, asset, expected) == expected
        except Exception:
            return False

    def resolve_session(self, snapshot, *, kind):
        """Fail closed until exact patient-session narration has been approved.

        The fixed summary-confirmation recording does not narrate a particular
        date, time, booking result or current status. The professional has a
        separate preference; patient audio mode cannot authorize their audio.
        COMPLETE itself is promoted to the session and has no intake audio.
        """
        if self._enabled is not True:
            raise AudioUnavailable("V8_INTAKE_AUDIO_DISABLED")
        if (type(kind) is not str or kind not in _SESSION_KINDS
                or type(snapshot) is not dict or snapshot.get("audio_enabled") is not True
                or type(snapshot.get("state")) is not dict):
            raise AudioUnavailable("V8_INTAKE_AUDIO_SNAPSHOT_INVALID")
        raise AudioUnavailable(APPROVED_NARRATION_REQUIRED)
