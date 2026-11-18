"""Narra uma fala do atendimento localmente, em português do Brasil."""
import shutil
import subprocess
from functools import lru_cache


@lru_cache(maxsize=2)
def verificar_voz_feminina(motor):
    vozes = subprocess.run([motor, "--voices=variant"], capture_output=True, text=True,
                           check=True, timeout=5).stdout
    for linha in vozes.splitlines():
        campos = linha.split()
        if len(campos) >= 5 and campos[2].endswith("F") and campos[4] == "!v/f3":
            return
    raise RuntimeError("Instale a variante de voz feminina f3 do eSpeak")


def sintetizar(fala):
    """Produz Ogg/Opus mono com eSpeak NG (ou eSpeak) e FFmpeg, sem rede."""
    if not isinstance(fala, str) or not fala.strip() or "\0" in fala:
        raise ValueError("Fala vazia ou inválida")
    motor = shutil.which("espeak-ng") or shutil.which("espeak")
    conversor = shutil.which("ffmpeg")
    if not motor or not conversor:
        raise RuntimeError("A narração requer eSpeak com voz pt-br e FFmpeg com libopus")
    verificar_voz_feminina(motor)
    onda = subprocess.run(
        [motor, "-v", "pt-br+f3", "-b", "1", "-s", "150", "--stdout", "--stdin"],
        input=fala.encode("utf-8"), capture_output=True, check=True, timeout=60,
    ).stdout
    opus = subprocess.run(
        [conversor, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "wav",
         "-i", "pipe:0", "-ac", "1", "-ar", "48000", "-c:a", "libopus",
         "-application", "voip", "-b:a", "32k", "-f", "ogg", "pipe:1"],
        input=onda, capture_output=True, check=True, timeout=60,
    ).stdout
    if not opus.startswith(b"OggS") or b"OpusHead" not in opus[:128]:
        raise ValueError("O conversor não produziu áudio Ogg/Opus")
    return opus
