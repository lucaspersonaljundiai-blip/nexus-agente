"""Read-only authority for the one approved NIA session image.

Construction and ``permits_binding`` perform no I/O. ``resolve`` and ``verify``
read the existing READY registry row and the pinned Meta metadata endpoint on
every call. They never upload, download the image, send, refresh, or retry.

Presentation descriptors use UTC ISO timestamps with six fractional digits
and ``Z``. The pure descriptor validator does not inspect today's clock or
credentials, so historical evidence can be validated after media expiry.
"""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hmac
import json
import re
import urllib.request
from urllib.parse import urlencode

from .v6_exclusive_meta_line import PHONE


IMAGE_SHA = "b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1"
IMAGE_SIZE = 1921134
GRAPH_VERSION = "v27.0"
MAX_METADATA_BYTES = 8192
REGISTRY_LIFETIME = timedelta(days=29)
_MEDIA_ID = re.compile(r"[0-9]{5,40}\Z")
_UTC_ISO = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z"
)
_DESCRIPTOR_FIELDS = {"version", "asset_sha256", "media_id", "expires_at"}
_STATUSES = frozenset({
    "V8_SESSION_IMAGE_UNAVAILABLE", "V8_SESSION_IMAGE_CONFIG_INVALID",
    "V8_SESSION_IMAGE_DISABLED", "V8_SESSION_IMAGE_PRESENTATION_INVALID",
    "V8_SESSION_IMAGE_REGISTRY_UNAVAILABLE", "V8_SESSION_IMAGE_METADATA_UNAVAILABLE",
    "V8_SESSION_IMAGE_EXPIRED", "V8_SESSION_IMAGE_PRESENTATION_CHANGED",
})


def utcnow():
    return datetime.now(timezone.utc)


class ImageUnavailable(PermissionError):
    """Fixed categories only; no private provider messages or configuration."""

    def __init__(self, status="V8_SESSION_IMAGE_UNAVAILABLE"):
        self.status = status if type(status) is str and status in _STATUSES else "V8_SESSION_IMAGE_UNAVAILABLE"
        super().__init__(self.status)


def _utc(value):
    if (type(value) is not datetime or value.tzinfo is None
            or value.utcoffset() is None):
        raise ValueError()
    return value.astimezone(timezone.utc)


def _iso(value):
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _descriptor_time(value):
    if type(value) is not str or not _UTC_ISO.fullmatch(value):
        raise ValueError()
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def validate_presentation(descriptor):
    """Return an exact, canonical copy; deliberately no current TTL check."""
    try:
        if (type(descriptor) is not dict or set(descriptor) != _DESCRIPTOR_FIELDS
                or type(descriptor["version"]) is not int or descriptor["version"] != 1
                or type(descriptor["asset_sha256"]) is not str or descriptor["asset_sha256"] != IMAGE_SHA
                or type(descriptor["media_id"]) is not str or not _MEDIA_ID.fullmatch(descriptor["media_id"])):
            raise ValueError()
        expiry = _descriptor_time(descriptor["expires_at"])
        return dict(version=1, asset_sha256=IMAGE_SHA, media_id=descriptor["media_id"], expires_at=_iso(expiry))
    except Exception:
        pass
    # Raise outside the handler so even __context__ retains no untrusted value.
    raise ImageUnavailable("V8_SESSION_IMAGE_PRESENTATION_INVALID")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def _invalid_constant(_value):
    raise ValueError()


def _approved_hash(value):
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
        return hmac.compare_digest(digest, bytes.fromhex(IMAGE_SHA))
    except (ValueError, UnicodeError):
        return False


def _approved_size(value):
    if type(value) is int:
        return value == IMAGE_SIZE
    return type(value) is str and value == str(IMAGE_SIZE)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SessionImageAuthority:
    def __init__(self, connect, access_token, phone_id, enabled, opener=None, clock=utcnow):
        if (not callable(connect) or type(access_token) is not str
                or not 32 <= len(access_token) <= 8192
                or any(not 33 <= ord(char) <= 126 for char in access_token)
                or type(phone_id) is not str or phone_id != PHONE
                or type(enabled) is not bool or not callable(clock)
                or opener is not None and not callable(opener)):
            raise ImageUnavailable("V8_SESSION_IMAGE_CONFIG_INVALID")
        self._connect, self._token, self._phone = connect, access_token, phone_id
        self._enabled, self._opener, self._clock = enabled, opener, clock

    def __repr__(self):
        return "SessionImageAuthority(<private configuration>)"

    def permits_binding(self, *, access_token, graph_version, phone_id):
        """Pure scope comparison for the transport; grants no SEND by itself."""
        return (self._enabled is True and type(access_token) is str
                and type(graph_version) is str and graph_version == GRAPH_VERSION
                and type(phone_id) is str and phone_id == self._phone
                and access_token.isascii() and hmac.compare_digest(access_token, self._token))

    def _registry(self, now):
        with closing(self._connect()) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT phone_id,asset_sha256,asset_size,state,media_id,updated_at "
                "FROM nexus_v7_test.media_assets "
                "WHERE phone_id=%s AND asset_sha256=%s AND asset_size=%s AND state='READY' "
                "AND updated_at>clock_timestamp()-interval '29 days' "
                "AND updated_at<=clock_timestamp()",
                (self._phone, IMAGE_SHA, IMAGE_SIZE),
            )
            row = cur.fetchone()
        if (type(row) not in (tuple, list) or len(row) != 6
                or row[0] != self._phone or row[1] != IMAGE_SHA
                or type(row[2]) is not int or row[2] != IMAGE_SIZE or row[3] != "READY"
                or type(row[4]) is not str or not _MEDIA_ID.fullmatch(row[4])):
            raise ImageUnavailable("V8_SESSION_IMAGE_REGISTRY_UNAVAILABLE")
        updated = _utc(row[5])
        expiry = updated + REGISTRY_LIFETIME
        if not updated <= now < expiry:
            raise ImageUnavailable("V8_SESSION_IMAGE_EXPIRED")
        return dict(version=1, asset_sha256=IMAGE_SHA, media_id=row[4], expires_at=_iso(expiry))

    def _metadata(self, media_id):
        url = "https://graph.facebook.com/" + GRAPH_VERSION + "/" + media_id + "?" + urlencode({"phone_number_id": self._phone})
        request = urllib.request.Request(url, method="GET", headers={
            "Authorization": "Bearer " + self._token, "Accept": "application/json",
        })
        open_url = self._opener or urllib.request.build_opener(_NoRedirect()).open
        with open_url(request, timeout=5) as response:
            if (type(response.status) is not int or response.status != 200
                    or response.geturl() != url):
                raise ImageUnavailable("V8_SESSION_IMAGE_METADATA_UNAVAILABLE")
            raw = response.read(MAX_METADATA_BYTES + 1)
            if type(raw) is not bytes or len(raw) > MAX_METADATA_BYTES:
                raise ImageUnavailable("V8_SESSION_IMAGE_METADATA_UNAVAILABLE")
            item = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)
        if (type(item) is not dict or type(item.get("id")) is not str or item["id"] != media_id
                or item.get("messaging_product") != "whatsapp" or item.get("mime_type") != "image/png"
                or not _approved_hash(item.get("sha256")) or not _approved_size(item.get("file_size"))):
            raise ImageUnavailable("V8_SESSION_IMAGE_METADATA_UNAVAILABLE")
        # The provider's short-lived download URL is neither returned nor fetched.

    def _attest(self, expected=None):
        if self._enabled is not True:
            raise ImageUnavailable("V8_SESSION_IMAGE_DISABLED")
        before = _utc(self._clock())
        if expected is not None and before >= _descriptor_time(expected["expires_at"]):
            raise ImageUnavailable("V8_SESSION_IMAGE_EXPIRED")
        descriptor = self._registry(before)
        if expected is not None and descriptor != expected:
            raise ImageUnavailable("V8_SESSION_IMAGE_PRESENTATION_CHANGED")
        self._metadata(descriptor["media_id"])
        after = _utc(self._clock())
        if not before <= after < _descriptor_time(descriptor["expires_at"]):
            raise ImageUnavailable("V8_SESSION_IMAGE_EXPIRED")
        return descriptor

    def resolve(self):
        """Fresh SELECT + metadata GET, or a fixed error without exception chains."""
        status = "V8_SESSION_IMAGE_UNAVAILABLE"
        try:
            return self._attest()
        except ImageUnavailable as error:
            status = error.status
        except Exception:
            pass
        raise ImageUnavailable(status)

    def verify(self, descriptor):
        """Recheck the exact saved asset, ID and deadline without extending it."""
        try:
            expected = validate_presentation(descriptor)
            return self._attest(expected) == expected
        except Exception:
            return False
