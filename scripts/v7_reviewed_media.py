"""Pinned edited recordings. Transcription review is not delivery authority."""
import base64
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path

RELEASE_SHA256 = 'db40f963c18bef798412f8fca300eaf870e81d022d098c74dfdd9aa6b9c75185'
V8_WELCOME_SHA256 = '66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f'
V8_WELCOME_SIZE = 301235


@dataclass(frozen=True, repr=False)
class ReviewedAsset:
    stage: str
    kind: str
    sha256: str
    data: bytes = field(repr=False)


def load_v8_welcome(root):
    root = Path(root).resolve(strict=True)
    source = root / 'private_assets' / 'v8_welcome.mp3'
    if (source.is_symlink() or source.resolve(strict=True).parent != root / 'private_assets'
            or source.stat().st_size != V8_WELCOME_SIZE):
        raise PermissionError('Reviewed V8 welcome recording unavailable')
    with source.open('rb') as stream:
        data = stream.read(V8_WELCOME_SIZE + 1)
    if hashlib.sha256(data).hexdigest() != V8_WELCOME_SHA256:
        raise PermissionError('Reviewed V8 welcome recording mismatch')
    return ReviewedAsset('welcome', 'audio', V8_WELCOME_SHA256, data)


def load_audio_release(root):
    root = Path(root).resolve(strict=True)
    path = root/'docs'/'V7_AUDIO_EDITED_RELEASE.json'
    if path.is_symlink():
        raise PermissionError('Reviewed audio release unavailable')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != RELEASE_SHA256:
        raise PermissionError('Reviewed audio release mismatch')
    release = json.loads(raw)
    assets = {}
    for row in release['assets']:
        if not row['solo_path']:
            continue
        if row['transcription_review_complete'] is not True:
            raise PermissionError('Recording has not been reviewed')
        source = root/row['file']
        if (source.is_symlink() or source.resolve(strict=True).parent != root/'private_assets'
                or source.stat().st_size > 1500000):
            raise PermissionError('Reviewed recording path unavailable')
        data = base64.b64decode(b''.join(source.read_bytes().split()), validate=True)
        if len(data) != row['size_bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise PermissionError('Reviewed recording bytes mismatch')
        if row['stage'] in assets:
            raise PermissionError('Duplicate reviewed audio stage')
        assets[row['stage']] = ReviewedAsset(row['stage'],'audio',row['sha256'],data)
    if set(assets) != {'welcome','motive','visit','exams','exam_kind',
                       'availability_lookup','slot_choice','summary_confirmation',
                       'booking_confirmed','conversation_end'}:
        raise PermissionError('Incomplete solo audio release')
    return assets
