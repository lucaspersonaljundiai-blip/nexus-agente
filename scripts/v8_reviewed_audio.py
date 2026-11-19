"""Exact user-supplied V8 recordings; local verification without transcoding."""
import base64
import hashlib
import json
from pathlib import Path
import re

from .v7_reviewed_media import ReviewedAsset


RELEASE_SHA256 = 'b39dc8450116effa31d386aaac82e44b876d81117450307c72ac68780a8c9b99'
_STAGES = frozenset(('welcome', 'voice_retry'))


def load_v8_recordings(root):
    root = Path(root).resolve(strict=True)
    manifest = root / 'docs' / 'V8_AUDIO_RECORDED_RELEASE.json'
    if manifest.is_symlink():
        raise PermissionError('Approved V8 recording release unavailable')
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != RELEASE_SHA256:
        raise PermissionError('Approved V8 recording release mismatch')
    release = json.loads(raw)
    if release.get('version') != 1 or type(release.get('assets')) is not list:
        raise PermissionError('Approved V8 recording release unavailable')
    assets = {}
    for row in release['assets']:
        if (type(row) is not dict or row.get('stage') not in _STAGES
                or row['stage'] in assets or row.get('approved_for_v8') is not True
                or row.get('source') != 'user_upload' or row.get('bytes_modified') is not False
                or type(row.get('sha256')) is not str
                or re.fullmatch(r'[0-9a-f]{64}', row['sha256']) is None
                or row.get('source_sha256') != row['sha256']
                or type(row.get('size_bytes')) is not int or not 0 < row['size_bytes'] < 1500000
                or type(row.get('file')) is not str):
            raise PermissionError('Approved V8 recording metadata mismatch')
        source = root / row['file']
        if (source.is_symlink() or source.resolve(strict=True).parent != root / 'private_assets'
                or source.stat().st_size > 2000000):
            raise PermissionError('Approved V8 recording path unavailable')
        data = base64.b64decode(b''.join(source.read_bytes().split()), validate=True)
        if len(data) != row['size_bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise PermissionError('Approved V8 recording bytes mismatch')
        assets[row['stage']] = ReviewedAsset(row['stage'], 'audio', row['sha256'], data)
    if set(assets) != _STAGES:
        raise PermissionError('Incomplete approved V8 recordings')
    return assets
