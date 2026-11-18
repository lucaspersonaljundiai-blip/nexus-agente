"""Synthesize the pilot's selected answers and summary locally in pt-BR."""
import ctypes as ct
from functools import lru_cache
import os
from pathlib import Path
from threading import Lock


_LOCK = Lock()
_CALLBACK = ct.CFUNCTYPE(ct.c_int, ct.POINTER(ct.c_short), ct.c_int, ct.c_void_p)
_SYNCHRONOUS = 2
_DONT_EXIT = 0x8000
_UTF8 = 1


@lru_cache(maxsize=1)
def _voice():
    from espeakng_loader import get_data_path, get_library_path

    engine = ct.CDLL(get_library_path())
    engine.espeak_Initialize.argtypes = (ct.c_int, ct.c_int, ct.c_char_p, ct.c_int)
    engine.espeak_SetVoiceByName.argtypes = (ct.c_char_p,)
    engine.espeak_SetSynthCallback.argtypes = (_CALLBACK,)
    engine.espeak_SetSynthCallback.restype = None
    engine.espeak_Synth.argtypes = (ct.c_char_p, ct.c_size_t, ct.c_uint, ct.c_int,
                                   ct.c_uint, ct.c_uint, ct.c_void_p, ct.c_void_p)
    rate = engine.espeak_Initialize(_SYNCHRONOUS, 0, os.fsencode(Path(get_data_path()).parent), _DONT_EXIT)
    if rate <= 0 or engine.espeak_SetVoiceByName(b'pt-br+f3') != 0:
        raise RuntimeError('Brazilian Portuguese voice unavailable')
    return engine, rate


def narrate_mp3(text):
    """Return a bounded MP3 composed from the persisted review, with no network I/O."""
    import lameenc

    if type(text) is not str or not text.strip() or len(text) > 900 or '\0' in text:
        raise ValueError('Exact pilot review speech required')
    raw = text.encode('utf-8')
    pcm = bytearray()
    with _LOCK:
        engine, rate = _voice()

        @_CALLBACK
        def collect(samples, count, _events):
            if samples and count > 0:
                size = count * ct.sizeof(ct.c_short)
                if len(pcm) + size > 2 * rate * 90:
                    return 1
                pcm.extend(ct.string_at(samples, size))
            return 0

        engine.espeak_SetSynthCallback(collect)
        try:
            result = engine.espeak_Synth(raw, len(raw)+1, 0, 1, 0, _UTF8, None, None)
        finally:
            engine.espeak_SetSynthCallback(_CALLBACK())
    if result != 0 or not pcm:
        raise RuntimeError('Pilot review speech unavailable')
    encoder = lameenc.Encoder()
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(1)
    encoder.set_bit_rate(48)
    encoder.set_quality(4)
    return bytes(encoder.encode(bytes(pcm)) + encoder.flush())
