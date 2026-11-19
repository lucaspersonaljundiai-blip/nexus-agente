"""Explicit, finite upload of approved V7 assets; never sends a message.

Claims are committed before provider I/O. Unknown/crashed uploads are held for
operator reconciliation; rerunning this command never retries a claimed asset.
"""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import hashlib
from pathlib import Path
import re

from .v7_reviewed_media import ReviewedAsset, load_audio_release

PHONE = '1368227223044885'
IMAGE_SHA = 'b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1'


def upload_once(connect, asset, upload, guard):
    if (type(asset) is not ReviewedAsset or asset.kind not in ('image', 'audio')
            or not asset.data or hashlib.sha256(asset.data).hexdigest() != asset.sha256
            or len(asset.data) > 16000000 or guard() is not True):
        raise PermissionError('Approved upload unavailable')
    binding = (PHONE, asset.sha256)
    with closing(connect()) as conn, conn:
        claimed = conn.execute(
            'INSERT INTO nexus_v7_test.media_assets '
            '(phone_id,asset_sha256,asset_size,state) VALUES(%s,%s,%s,\'ATTEMPTED\') '
            'ON CONFLICT DO NOTHING RETURNING 1',
            (*binding, len(asset.data))).fetchone() == (1,)
        if not claimed:
            row = conn.execute('SELECT state,asset_size,updated_at>clock_timestamp()-'
                "interval '29 days' FROM nexus_v7_test.media_assets "
                'WHERE phone_id=%s AND asset_sha256=%s', binding).fetchone()
            return 'EXISTING_READY' if row == ('READY',len(asset.data),True) else 'HELD_EXISTING'
    # The committed claim survives a process crash or a failed receipt commit.
    state, reference = 'UNKNOWN', None
    try:
        if guard() is True:
            from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult
            result = upload(asset)
            if type(result) is GraphResult:
                if result.state == 'rejected':
                    state = 'REJECTED'
                elif (result.state == 'accepted' and type(result.reference) is str
                      and re.fullmatch(r'[0-9]{5,40}', result.reference)):
                    state, reference = 'READY', result.reference
    except Exception:
        pass
    with closing(connect()) as conn, conn:
        updated = conn.execute('UPDATE nexus_v7_test.media_assets SET state=%s,media_id=%s,'
            'updated_at=clock_timestamp() WHERE phone_id=%s AND asset_sha256=%s '
            "AND state='ATTEMPTED' RETURNING 1", (state,reference,*binding)).fetchone()
        if updated != (1,):
            raise PermissionError('Upload receipt unavailable; do not retry')
    return state


def main(args=None):
    import os
    import sys
    from .v6_private_pilot_runtime import owner_connection, WORKER
    from .v6_exclusive_meta_line import V6ExclusiveMetaLine
    from .v6_welcome_assets import load_welcome_assets
    from nexus_integrado.nexus_adaptacao.nia_welcome_image import MetaImageTransport
    env = os.environ
    args = sys.argv[1:] if args is None else args
    if (env.get('RENDER_SERVICE_ID') != WORKER
            or env.get('NEXUS_V7_REVIEWED_UPLOAD_APPROVED') != 'YES'):
        raise PermissionError('Explicit private upload approval required')
    if args not in ([], ['v8']):
        raise ValueError('Explicit approved audio release required')
    v8 = args == ['v8']
    if v8 and env.get('NEXUS_V8_REVIEWED_UPLOAD_APPROVED') != 'YES':
        raise PermissionError('Explicit private V8 upload approval required')
    root = Path(__file__).resolve().parents[1]
    audios = load_audio_release(root, v8=v8)
    image, _ = load_welcome_assets(root)
    assets = (ReviewedAsset('welcome','image',IMAGE_SHA,image.data), *audios.values())
    token = env['NEXUS_V6_META_ACCESS_TOKEN']
    line = V6ExclusiveMetaLine(access_token=token,graph_version='v27.0',enabled=True)
    wire = MetaImageTransport(dict(phone=PHONE,version='v27.0',meta_token=token,
                                  recipient='5511995814886'),enabled=True)
    until = datetime.now(timezone.utc) + timedelta(minutes=15)
    def guard():
        return (datetime.now(timezone.utc) < until and
                line.verify(access_token=token,graph_version='v27.0',phone_number_id=PHONE))
    for asset in assets:
        state = upload_once(lambda:owner_connection(env),asset,
            lambda a: wire.upload_png(a.data) if a.kind=='image' else wire.upload_mp3(a.data),guard)
        print(asset.stage,asset.kind,state,flush=True)
        if state not in ('READY','EXISTING_READY'):
            sys.exit(2)
    print(f'{"V8" if v8 else "V7"}_APPROVED_ASSETS_READY {len(assets)}; WHATSAPP_MESSAGES_SENT 0',flush=True)


if __name__ == '__main__':
    main()
