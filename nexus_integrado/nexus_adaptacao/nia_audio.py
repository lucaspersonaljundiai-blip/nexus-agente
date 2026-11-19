"""Recorded NIA audio integration. Default off; no import-time I/O or grants.

Host supplies the pinned owner-approved catalog, private audio directory, fresh
state authorization and the EXISTING operator sender configuration/ledger.
State facts must come from the trusted conversation/booking authority, never
HTTP JSON. A callback or dataclass construction alone is not authentication.
No Calendar writes, STT, generated voice, public media URL or new send endpoint.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
from pathlib import Path
import re
import secrets
import ssl

from . import operator_whatsapp_send as operator

PHONE = '1368227223044885'
MAX_AUDIO = 16_000_000
_MEDIA = re.compile(r'[0-9]{5,40}\Z')
_SHA = re.compile(r'[0-9a-f]{64}\Z')
_CLIP = re.compile(r'nia_[a-z_]+_v1\Z')
_FILE = re.compile(r'audios/[0-9]{2}_[a-z_]+\.mp3\Z')
CATALOG_SHA256 = 'c12bc61fb3655ea36552fe0180227f409cb61f0246d1bb17b4b6b26597fbdc5f'


class AudioRejected(PermissionError):
    """Sanitized rejection; never include credential, recipient or provider text."""


def require(value):
    if value is not True:
        raise AudioRejected('Recorded audio unavailable or unauthorized')


def _aware(value):
    require(type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None)
    return value


@dataclass(frozen=True)
class Clip:
    number: int
    clip_id: str
    sha256: str
    file: str
    size: int
    conditions: tuple[str, ...]
    mode: str
    text: str | None


class Catalog:
    def __init__(self, raw, *, expected_sha256):
        require(type(raw) is bytes and 0 < len(raw) <= 131072)
        require(type(expected_sha256) is str and _SHA.fullmatch(expected_sha256) is not None)
        require(hashlib.sha256(raw).hexdigest() == expected_sha256)
        data = json.loads(raw, object_pairs_hook=operator._pairs)
        require(type(data) is dict and data.get('clip_count') == 30 and type(data.get('clips')) is list)
        clips = {}
        for c in data['clips']:
            require(type(c) is dict)
            n = c['number']
            require(type(n) is int and 1 <= n <= 30 and n not in clips)
            require(type(c['clip_id']) is str and _CLIP.fullmatch(c['clip_id']) is not None)
            require(type(c['sha256']) is str and _SHA.fullmatch(c['sha256']) is not None)
            require(type(c['file']) is str and _FILE.fullmatch(c['file']) is not None)
            require(type(c['size_bytes']) is int and 0 < c['size_bytes'] <= MAX_AUDIO)
            conditions = c['required_state_conditions']
            require(type(conditions) is list and len(conditions) > 0
                and all(type(x) is str and re.fullmatch('[a-z_]{3,80}', x) is not None for x in conditions))
            require(c['delivery_mode'] in ('audio_and_text_when_authorized',
                'text_only_reference', 'requires_explicit_final_ack_policy'))
            require(c['expected_script'] is None or type(c['expected_script']) is str)
            clips[n] = Clip(n,c['clip_id'],c['sha256'],c['file'],c['size_bytes'],
                tuple(conditions),c['delivery_mode'],c['expected_script'])
        require(set(clips) == set(range(1,31)) and len({c.clip_id for c in clips.values()}) == 30)
        self._clips = clips

    def clip(self, number):
        require(type(number) is int and number in self._clips)
        return self._clips[number]

    def bytes_for(self, root, number):
        clip = self.clip(number)
        root = Path(root).resolve(strict=True)
        path = root / clip.file
        require(not path.is_symlink() and path.resolve(strict=True).parent == root / 'audios')
        with path.open('rb') as stream:
            data = stream.read(MAX_AUDIO + 1)
        require(len(data) == clip.size and hashlib.sha256(data).hexdigest() == clip.sha256)
        return data


def approved_catalog():
    """Read the exact catalog supplied/identified by the owner; no activation."""
    return Catalog(Path(__file__).with_name('nia_audio_catalog_v1.json').read_bytes(),
        expected_sha256=CATALOG_SHA256)


@dataclass(frozen=True, repr=False)
class AudioState:
    """Trusted DB-derived state snapshot, NOT a human/session/consent issuer."""
    recipient: str = field(repr=False)
    clip_id: str
    source_event: str
    expires_at: datetime
    consent: bool = False
    audio_enabled: bool = False
    stopped: bool = True
    channel_window_open: bool = False
    facts: frozenset[str] = frozenset()


def check_state(clip, state, *, recipient, source_event, now):
    require(type(clip) is Clip and type(state) is AudioState)
    require(type(source_event) is str and _SHA.fullmatch(source_event) is not None)
    require((state.recipient,state.clip_id,state.source_event) == (recipient,clip.clip_id,source_event))
    require(type(state.facts) is frozenset and all(type(v) is str for v in state.facts))
    require(state.consent is True and state.audio_enabled is True
        and state.stopped is False and state.channel_window_open is True)
    # The text-only acknowledgement must NEVER play an audio. A final STOP
    # acknowledgement is deliberately text-only too until separately reviewed.
    require(clip.mode == 'audio_and_text_when_authorized' and clip.number not in (18,27))
    require(_aware(now) + timedelta(seconds=30) < _aware(state.expires_at))
    require(set(clip.conditions) <= state.facts)
    require('paired_text_accepted' in state.facts)
    # These recordings invite voice input; do not invite an unsupported input.
    if clip.number in (2,6,7,11,13,16):
        require('patient_audio_input_ready' in state.facts)
    return True


@dataclass(frozen=True, repr=False)
class GraphResult:
    state: str
    reference: str | None = field(default=None, repr=False)
    error_code: int | None = None


class MetaAudioTransport:
    """Explicitly bound Meta test line, TLS and bounded replies."""
    def __init__(self, config, *, enabled=False, allowed_phone_id=PHONE):
        require(enabled is True and type(config) is dict
            and type(allowed_phone_id) is str and re.fullmatch(r'[1-9][0-9]{4,39}', allowed_phone_id)
            and config.get('phone') == allowed_phone_id)
        require(type(config.get('version')) is str and operator._VERSION.fullmatch(config['version']) is not None)
        token = config.get('meta_token')
        require(type(token) is str and 32 <= len(token) <= 8192 and all(33 <= ord(c) <= 126 for c in token))
        self._config = dict(config)

    def __repr__(self): return 'MetaAudioTransport(<private test-line credentials>)'

    def _post(self, suffix, data, content_type, *, upload):
        con = None
        try:
            con = http.client.HTTPSConnection('graph.facebook.com', timeout=10,
                context=ssl.create_default_context())
            con.set_debuglevel(0)
            con.request('POST','/'+self._config['version']+'/'+self._config['phone']+'/'+suffix,
                body=data, headers={'Authorization':'Bearer '+self._config['meta_token'],
                    'Content-Type':content_type,'Accept':'application/json'})
            response = con.getresponse()
            raw = response.read(8193)
            if len(raw) > 8192: return GraphResult('unknown')
            payload = json.loads(raw, object_pairs_hook=operator._pairs)
            if response.status != 200:
                code = operator._numeric_error(payload)
                return GraphResult('rejected' if 400 <= response.status < 500 and code is not None else 'unknown',error_code=code)
            if upload:
                reference = payload.get('id') if type(payload) is dict else None
                require(type(reference) is str and _MEDIA.fullmatch(reference) is not None)
            else:
                messages = payload.get('messages') if type(payload) is dict else None
                require(type(messages) is list and len(messages) == 1 and type(messages[0]) is dict)
                reference = messages[0].get('id')
                require(type(reference) is str and operator._PROVIDER.fullmatch(reference) is not None)
            return GraphResult('accepted',reference)
        except Exception:
            return GraphResult('unknown')
        finally:
            if con is not None:
                try: con.close()
                except Exception: pass

    def upload_mp3(self, data):
        require(type(data) is bytes and 0 < len(data) <= MAX_AUDIO)
        boundary = 'nia' + secrets.token_hex(24)
        require(boundary.encode() not in data)
        prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\naudio/mpeg\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="nia.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n').encode('ascii')
        body = prefix + data + f'\r\n--{boundary}--\r\n'.encode('ascii')
        return self._post('media',body,'multipart/form-data; boundary='+boundary,upload=True)

    def send_audio(self, recipient, media_id):
        require(type(recipient) is str and recipient == self._config.get('recipient')
            and operator._PHONE.fullmatch(recipient) is not None)
        require(type(media_id) is str and _MEDIA.fullmatch(media_id) is not None)
        payload = {'messaging_product':'whatsapp','recipient_type':'individual',
            'to':recipient,'type':'audio','audio':{'id':media_id}}
        return self._post('messages',json.dumps(payload,separators=(',',':')).encode(),
            'application/json',upload=False)


ASSET_SCHEMA_SQL = '''CREATE TABLE public.nexus_nia_audio_assets_v1 (
 phone_id TEXT NOT NULL, clip_id TEXT NOT NULL,
 asset_sha256 TEXT NOT NULL CHECK(asset_sha256 ~ '^[0-9a-f]{64}$'),
 asset_size BIGINT NOT NULL CHECK(asset_size>0 AND asset_size<=16000000),
 state TEXT NOT NULL CHECK(state IN ('attempted','ready','rejected','unknown')),
 media_id TEXT, error_code BIGINT,
 attempted_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(phone_id,clip_id),
 CHECK((state='ready' AND media_id IS NOT NULL AND media_id ~ '^[0-9]{5,40}$')
    OR (state<>'ready' AND media_id IS NULL))
);
REVOKE ALL ON public.nexus_nia_audio_assets_v1 FROM PUBLIC;
'''


class MediaRegistry:
    """Private admin owns uploads; runtime may only read an approved registry.

    No DDL/grants here. A claim COMMIT precedes the one upload. An unknown
    outcome/COMMIT or rejected upload is retained, never retried automatically.
    This registry stores media IDs/hashes only, never tokens or public URLs.
    """
    def __init__(self, connect):
        require(callable(connect))
        self.connect = connect

    def lookup(self, clip):
        # Uploaded Meta media IDs last 30 days; keep a one-day margin.
        # This is asset retention, independent of the 24-hour channel window.
        require(type(clip) is Clip)
        with self.connect() as con, con.cursor() as cur:
            cur.execute('SELECT asset_sha256,asset_size,state,media_id,'
                'updated_at > CURRENT_TIMESTAMP - INTERVAL \'29 days\' '
                'FROM public.nexus_nia_audio_assets_v1 WHERE phone_id=%s AND clip_id=%s', (PHONE,clip.clip_id))
            row = cur.fetchone()
        require(row is not None and row[:3] == (clip.sha256,clip.size,'ready') and row[4] is True)
        require(type(row[3]) is str and _MEDIA.fullmatch(row[3]) is not None)
        return row[3]

    def upload_once(self, clip, data, wire, *, guard):
        require(type(clip) is Clip and type(data) is bytes and callable(guard))
        require(len(data) == clip.size and hashlib.sha256(data).hexdigest() == clip.sha256)
        require(guard() is True)
        with self.connect() as con, con.cursor() as cur:
            cur.execute('INSERT INTO public.nexus_nia_audio_assets_v1 '
                '(phone_id,clip_id,asset_sha256,asset_size,state,attempted_at,updated_at) '
                "VALUES(%s,%s,%s,%s,'attempted',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) "
                'ON CONFLICT DO NOTHING RETURNING clip_id', (PHONE,clip.clip_id,clip.sha256,clip.size))
            claimed = cur.fetchone() == (clip.clip_id,)
        if not claimed:
            with self.connect() as con, con.cursor() as cur:
                cur.execute('SELECT asset_sha256,asset_size,state FROM public.nexus_nia_audio_assets_v1 WHERE phone_id=%s AND clip_id=%s',
                    (PHONE,clip.clip_id))
                existing=cur.fetchone()
            require(existing is not None and existing[:2]==(clip.sha256,clip.size))
            return {'state':'existing' if existing[2]=='ready' else 'blocked_existing_attempt',
                'external_attempts':0,'retry_allowed':False}
        require(guard() is True)
        result = wire.upload_mp3(data)
        require(type(result) is GraphResult and result.state in ('accepted','rejected','unknown'))
        if result.state == 'accepted': require(type(result.reference) is str and _MEDIA.fullmatch(result.reference) is not None)
        with self.connect() as con, con.cursor() as cur:
            cur.execute('UPDATE public.nexus_nia_audio_assets_v1 SET state=%s,media_id=%s,error_code=%s,updated_at=CURRENT_TIMESTAMP '
                "WHERE phone_id=%s AND clip_id=%s AND asset_sha256=%s AND state='attempted' RETURNING clip_id",
                ('ready' if result.state == 'accepted' else result.state,result.reference,result.error_code,PHONE,clip.clip_id,clip.sha256))
            require(cur.fetchone() == (clip.clip_id,))
        return {'state':'ready' if result.state=='accepted' else result.state,
            'error_code':result.error_code,'external_attempts':1,'retry_allowed':False}


def send_recorded_audio_once(config, *, clip, media_id, source_event, state_loader,
        wire, clock, request_id, enabled=False, private_receipt_sink=None):
    """Internal trusted caller only. The public text endpoint remains unchanged.

    Reuses the existing operator claim, result and receipt ledger. The injected
    state loader re-reads current protected state before/after claiming and
    immediately before HTTP. Supplying facts from request JSON is forbidden.
    No text is fabricated; the host must separately persist/send the appropriate
    text or button message, and suppress audio if that output is unconfirmed.
    """
    require(enabled is True and config.get('audio_enabled') is True)
    require(callable(state_loader) and callable(clock) and type(clip) is Clip)
    require(type(media_id) is str and _MEDIA.fullmatch(media_id) is not None)
    require(type(request_id) is str and operator._ID.fullmatch(request_id) is not None)
    require(private_receipt_sink is None or callable(private_receipt_sink))
    recipient = config['recipient']
    require(operator._PHONE.fullmatch(recipient) is not None and config['phone'] == PHONE)
    def guard():
        return check_state(clip,state_loader(),recipient=recipient,source_event=source_event,now=clock())
    guard()
    recipient_digest = operator._digest(config,'operator-recipient',config['clinic'],recipient)
    payload_digest = operator._digest(config,'operator-audio-payload-v1',config['clinic'],
        PHONE,recipient,clip.clip_id,clip.sha256,media_id,source_event)
    if not operator._claim(config,request_id,recipient_digest,payload_digest):
        result = operator.status(config,request_id)
        result['external_attempts_this_call'] = 0
        return result
    guard()
    result = wire.send_audio(recipient,media_id)
    require(type(result) is GraphResult and result.state in ('accepted','rejected','unknown'))
    if result.state == 'accepted':
        require(type(result.reference) is str and operator._PROVIDER.fullmatch(result.reference) is not None)
        if private_receipt_sink is not None:
            private_receipt_sink(request_id,result.reference)
    return operator._complete_attempt(config,request_id,recipient_digest,
        result.state,result.reference,result.error_code)
