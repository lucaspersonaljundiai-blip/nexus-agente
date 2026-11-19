"""Bounded local pt-BR recognition for the isolated WhatsApp pilot."""
import base64
from functools import lru_cache
import hashlib
import hmac
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit
import urllib.request

from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import _NoRedirect
from .v6_exclusive_meta_line import LEGACY_META
from .v7_conversation import prompt_labels

MODEL_NAME = 'ggml-small-q5_1.bin'
MODEL_URL = ('https://huggingface.co/ggerganov/whisper.cpp/resolve/'
             'f281eb45af861ab5e5297d23694b7d46e090c02c/' + MODEL_NAME)
MODEL_SHA256 = 'ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb'
MAX_MEDIA = 2 * 1024 * 1024
RATE = 16000
MAX_SECONDS = 30
_LOCK = Lock()

ALIASES = {
    'mode': {'voz':'Por voz', 'texto':'Por texto', 'prefiro voz':'Por voz',
             'prefiro por voz':'Por voz', 'prefiro texto':'Por texto', 'prefiro por texto':'Por texto'},
    'motive': {'quero uma avaliacao':'Avaliação', 'quero uma limpeza':'Limpeza',
               'quero uma revisao':'Revisão'},
    'visit': {'e minha primeira consulta':'Primeira consulta', 'e um retorno':'Retorno'},
    'exams': {'vou levar':'Sim', 'vou levar exames':'Sim', 'vou apresentar exames':'Sim',
              'nao vou levar':'Não', 'nao vou levar exames':'Não',
              'nao vou apresentar exames':'Não', 'ainda nao sei':'Não sei'},
    'exam_kind': {'uma radiografia':'Radiografia', 'com uma radiografia':'Radiografia',
                  'uma tomografia':'Tomografia', 'com uma tomografia':'Tomografia', 'outro exame':'Outro'},
}
REVIEW_ALIASES = {'confirmo':'Confirmar', 'sim confirmo':'Confirmar', 'pode confirmar':'Confirmar',
                  'quero confirmar':'Confirmar', 'quero corrigir':'Corrigir', 'voltar':'Corrigir'}


def normalize(text):
    decomposed = unicodedata.normalize('NFKD', text.casefold())
    stripped = ''.join(char for char in decomposed if not unicodedata.combining(char))
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', stripped).split())


def answer_choice(stage, speech):
    phrase = normalize(speech).removeprefix('eu ')
    aliases = REVIEW_ALIASES if stage.startswith('review_') else ALIASES.get(stage,{})
    selected = normalize(aliases.get(phrase, phrase))
    for index, label in enumerate(prompt_labels(stage), 1):
        if selected == normalize(label):
            return str(index)
    return None


def _check_model(path):
    with path.open('rb') as source:
        return hmac.compare_digest(hashlib.file_digest(source, 'sha256').hexdigest(), MODEL_SHA256)


def prepare_model():
    directory = Path.home()/'.cache'/'nexus-v8-voice'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory/MODEL_NAME
    if path.is_file() and _check_model(path):
        return path
    temporary = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as target:
            temporary = Path(target.name)
            with urllib.request.urlopen(MODEL_URL, timeout=12) as response:
                size = 0
                for chunk in iter(lambda: response.read(1024 * 1024), b''):
                    size += len(chunk)
                    if size > 192 * 1024 * 1024:
                        raise ValueError('Unexpected speech model size')
                    target.write(chunk)
        if not _check_model(temporary):
            raise ValueError('Unexpected speech model digest')
        temporary.replace(path)
        return path
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _checksum(data, supplied):
    digest = hashlib.sha256(data).digest()
    if len(supplied) == 64:
        return hmac.compare_digest(digest.hex(), supplied.lower())
    return hmac.compare_digest(base64.b64encode(digest).decode('ascii'), supplied)


def download_voice(reply, *, token, phone_id=LEGACY_META.phone_id,
                   graph_version=LEGACY_META.version, opener=None):
    """Only the signed note ID and bound Meta line can be fetched."""
    if (not re.fullmatch(r'[1-9][0-9]{4,39}', phone_id)
            or not re.fullmatch(r'v[0-9]{1,2}\.[0-9]{1,2}', graph_version)):
        raise ValueError('Invalid Meta media binding')
    open_url = opener or urllib.request.build_opener(_NoRedirect()).open
    headers = {'Authorization': 'Bearer ' + token}
    meta_url = f'https://graph.facebook.com/{graph_version}/{reply.media_id}?' + urlencode({'phone_number_id': phone_id})
    with open_url(urllib.request.Request(meta_url, headers=headers), timeout=8) as response:
        raw = response.read(8193)
        if response.status != 200 or len(raw) > 8192:
            raise ValueError('Meta media metadata unavailable')
    item = json.loads(raw)
    if (item.get('id') != reply.media_id or item.get('messaging_product') != 'whatsapp'
            or item.get('mime_type','').split(';',1)[0].strip().lower() != 'audio/ogg'
            or type(item.get('file_size')) is not int or not 0 < item['file_size'] <= MAX_MEDIA):
        raise ValueError('Unexpected media metadata')
    url = item['url']
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.netloc != 'lookaside.fbsbx.com'
            or parts.path != '/whatsapp_business/attachments/' or parts.fragment
            or parse_qs(parts.query).get('mid') != [reply.media_id]):
        raise ValueError('Unrecognized Meta media URL')
    with open_url(urllib.request.Request(url, headers=headers), timeout=8) as response:
        audio = response.read(MAX_MEDIA + 1)
        if response.status != 200 or len(audio) != item['file_size']:
            raise ValueError('Incomplete Meta voice note')
    if (not _checksum(audio, reply.media_sha256)
            or not _checksum(audio, item.get('sha256',''))):
        raise ValueError('Meta voice note checksum mismatch')
    return audio


def _decode(audio):
    import av
    import numpy as np

    if not audio.startswith(b'OggS') or b'OpusHead' not in audio[:128] or len(audio) > MAX_MEDIA:
        raise ValueError('Expected a bounded Opus voice note')
    resampler = av.AudioResampler(format='flt', layout='mono', rate=RATE)
    chunks = []
    count = 0
    with av.open(BytesIO(audio), format='ogg') as container:
        streams = container.streams.audio
        if len(streams) != 1 or streams[0].codec_context.name != 'opus':
            raise ValueError('Expected a single Opus audio stream')
        for frame in container.decode(streams[0]):
            for sample in resampler.resample(frame):
                count += sample.samples
                if count > MAX_SECONDS * RATE:
                    raise ValueError('Voice note too long')
                chunks.append(sample.to_ndarray().ravel())
    for frame in resampler.resample(None):
        count += frame.samples
        chunks.append(frame.to_ndarray().ravel())
    if not chunks or count > MAX_SECONDS * RATE:
        raise ValueError('Invalid voice note length')
    signal = np.concatenate(chunks)
    if not np.isfinite(signal).all() or np.max(np.abs(signal)) < 0.006:
        raise ValueError('Voice note contains no audible speech')
    return signal


@lru_cache(maxsize=1)
def _model(path):
    from pywhispercpp.model import Model

    if not path.is_file() or not _check_model(path):
        raise ValueError('Speech model unavailable')
    return Model(str(path), language='pt', translate=False, no_context=True, n_threads=1,
                 print_progress=False, print_realtime=False, redirect_whispercpp_logs_to=None,
                 no_timestamps=True, temperature_inc=0.0,
                 params_sampling_strategy=1, beam_search={'beam_size':3, 'patience':1.0},
                 context_params={'use_gpu':False, 'flash_attn':True})


def prepare_recognizer():
    import av  # Verify the local decoder is installed before opening the test.

    if not av.codec.Codec('opus','r').is_decoder:
        raise ValueError('Opus decoder unavailable')
    path = prepare_model()
    _model(path)
    return path


def transcribe(audio, *, model_path, stage=None):
    """Return a complete confident phrase, or ask the participant to retry."""
    import numpy as np
    import _pywhispercpp as whisper

    waveform = _decode(audio)
    with _LOCK:
        model = _model(model_path)
        deadline = monotonic() + 30

        def decode(signal, minimum_context):
            # Whisper frames span 20 ms. Use the actual note length plus
            # padding instead of encoding 30 seconds of silence for a reply.
            context = min(1500, max(minimum_context, (len(signal)+319)//320 + 128))
            segments = model.transcribe(signal, audio_ctx=context,
                                        abort_callback=lambda: monotonic() >= deadline)
            if not segments or monotonic() >= deadline:
                return '', ()
            ctx = model._ctx
            end = whisper.whisper_token_eot(ctx)
            words = []
            for i, _ in enumerate(segments):
                for j in range(whisper.whisper_full_n_tokens(ctx,i)):
                    word = whisper.whisper_full_get_token_text(ctx,i,j)
                    if whisper.whisper_full_get_token_id(ctx,i,j) < end and any(c.isalnum() for c in word):
                        words.append((word.strip(), whisper.whisper_full_get_token_p(ctx,i,j)))
            return ' '.join(part.text for part in segments), tuple(words)

        first, probabilities = decode(waveform, 512)
        if probabilities and all(math.isfinite(p) and p >= 0.65 for _,p in probabilities):
            return first
        is_review = stage is not None and stage.startswith('review_')
        if (is_review and probabilities and answer_choice(stage,first) is not None
                and all(math.isfinite(p) and p >= 0.25 for _,p in probabilities)
                and sum(p for _,p in probabilities)/len(probabilities) >= 0.67):
            return first
        if monotonic() >= deadline:
            raise ValueError('Voice recognition deadline reached')
        second, repeated = decode(np.pad(waveform,(RATE//2,RATE//2)), 640)
        strict = (bool(repeated)
                  and all(math.isfinite(p) and p >= (0.4 if i == 0 and normalize(word) in ('eu','com')
                          and len(repeated)>1 else 0.65) for i,(word,p) in enumerate(repeated)))
        if normalize(first) and normalize(first) == normalize(second) and strict:
            return second
        # Short confirmations may split a single word into several tokens.
        # Both decodes must independently agree on the exact review button.
        if (is_review and repeated and answer_choice(stage,first) is not None
                and answer_choice(stage,first) == answer_choice(stage,second)
                and all(math.isfinite(p) and p >= 0.22 for _,p in repeated)
                and sum(p for _,p in repeated)/len(repeated) >= 0.62):
            return second
        raise ValueError('Unclear voice note')
