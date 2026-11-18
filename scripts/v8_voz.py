"""Narra uma fala do atendimento localmente, em português do Brasil."""
import shutil
import subprocess


def sintetizar(fala):
    """Produz Ogg/Opus mono com eSpeak NG (ou eSpeak) e FFmpeg, sem rede."""
    if not isinstance(fala, str) or not fala.strip() or "\0" in fala:
        raise ValueError("Fala vazia ou inválida")
    motor = shutil.which("espeak-ng") or shutil.which("espeak")
    conversor = shutil.which("ffmpeg")
    if not motor or not conversor:
        raise RuntimeError("A narração requer eSpeak com voz pt-br e FFmpeg com libopus")
    onda = subprocess.run(
        [motor, "-v", "pt-br", "-b", "1", "-s", "150", "--stdout", "--stdin"],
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
