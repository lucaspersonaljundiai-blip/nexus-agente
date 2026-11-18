"""Transcrição local de notas de voz Ogg/Opus com whisper.cpp multilíngue."""
import json
import math
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import wave


class AudioIncompreensivel(ValueError):
    pass


class EscutaIndisponivel(RuntimeError):
    pass


def _texto_reconhecido(resultado):
    if (resultado["model"]["multilingual"] is not True or
            resultado["params"]["translate"] is not False or resultado["result"]["language"] != "pt"):
        raise EscutaIndisponivel("O reconhecimento precisa usar português sem tradução")
    partes = []
    for segmento in resultado["transcription"]:
        texto = segmento["text"].strip()
        palavras = [token for token in segmento["tokens"]
                    if any(c.isalnum() for c in token["text"]) and not token["text"].startswith("[_")]
        if not palavras or not texto:
            raise AudioIncompreensivel()
        # Uma palavra incerta pode inverter uma resposta curta, por exemplo "não".
        for token in palavras:
            p = token["p"]
            if type(p) not in (float, int) or not math.isfinite(p) or not 0.65 <= p <= 1.0:
                raise AudioIncompreensivel()
        partes.append(texto)
    if not partes:
        raise AudioIncompreensivel()
    return " ".join(partes)


def transcrever(audio, *, modelo):
    """Retorna a fala ou distingue áudio ilegível de indisponibilidade do motor."""
    if (not isinstance(audio, bytes) or len(audio) > 16 * 1024 * 1024 or
            not audio.startswith(b"OggS") or b"OpusHead" not in audio[:128]):
        raise AudioIncompreensivel()
    conversor = shutil.which("ffmpeg")
    motor = shutil.which("whisper-cli")
    if not conversor or not motor or not modelo or not Path(modelo).is_file():
        raise EscutaIndisponivel("Instale whisper-cli, um modelo multilíngue local e FFmpeg")
    with TemporaryDirectory(prefix="nia-escuta-") as pasta:
        onda = Path(pasta) / "entrada.wav"
        saida = Path(pasta) / "resultado"
        try:
            conversao = subprocess.run(
                [conversor, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe",
                 "-f", "ogg", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1",
                 "-ar", "16000", "-t", "121", "-c:a", "pcm_s16le", str(onda)],
                input=audio, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
            if conversao.returncode:
                raise AudioIncompreensivel()
            with wave.open(str(onda), "rb") as pcm:
                if not pcm.getnframes():
                    raise AudioIncompreensivel()
                if pcm.getnframes() > 120 * pcm.getframerate():
                    raise AudioIncompreensivel("Envie uma resposta com até dois minutos")
            subprocess.run(
                [motor, "-m", str(modelo), "-l", "pt", "-ng", "-ojf", "-of", str(saida), "-f", str(onda)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=120,
            )
            with saida.with_suffix(".json").open(encoding="utf-8") as arquivo:
                return _texto_reconhecido(json.load(arquivo))
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError,
                AttributeError, wave.Error, EOFError) as exc:
            raise EscutaIndisponivel("Falha no reconhecimento local") from exc
