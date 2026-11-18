"""Transcrição local de notas de voz Ogg/Opus com whisper.cpp multilíngue."""
import json
import math
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unicodedata
import wave


class AudioIncompreensivel(ValueError):
    pass


class EscutaIndisponivel(RuntimeError):
    pass


class PalavraIncerta(AudioIncompreensivel):
    pass


def _palavras(texto):
    return "".join(c if c.isalnum() else " " for c in unicodedata.normalize("NFC", texto).casefold()).split()


def _texto_reconhecido(resultado, *, inicio_reouvido=False):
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
        for indice, token in enumerate(palavras):
            p = token["p"]
            pronome = (inicio_reouvido and not partes and indice == 0 and len(palavras) > 1
                       and token["text"].strip().casefold() == "eu")
            minimo = 0.4 if pronome else 0.65
            if type(p) not in (float, int) or not math.isfinite(p) or not minimo <= p <= 1.0:
                raise PalavraIncerta()
        partes.append(texto)
    if not partes:
        raise AudioIncompreensivel()
    return " ".join(partes)


def _conciliar_leituras(primeira, segunda):
    def palavras(resultado):
        return _palavras(" ".join(s["text"] for s in resultado["transcription"]))

    if palavras(primeira) != palavras(segunda):
        raise AudioIncompreensivel()
    # O pronome inicial é opcional na gramática da triagem. Só toleramos
    # incerteza nele quando as duas leituras concordam com a frase inteira.
    try:
        return _texto_reconhecido(segunda, inicio_reouvido=True)
    except PalavraIncerta:
        return _texto_reconhecido(primeira, inicio_reouvido=True)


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
            def reconhecer(entrada):
                subprocess.run(
                    [motor, "-m", str(modelo), "-l", "pt", "-ng", "-ojf", "-of", str(saida), "-f", str(entrada)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=120,
                )
                with saida.with_suffix(".json").open(encoding="utf-8") as arquivo:
                    return json.load(arquivo)

            primeira = reconhecer(onda)
            try:
                return _texto_reconhecido(primeira)
            except PalavraIncerta:
                # Altera o alinhamento da janela acústica mantendo a fala completa.
                acolchoada = Path(pasta) / "segunda.wav"
                with wave.open(str(onda), "rb") as origem, wave.open(str(acolchoada), "wb") as destino:
                    destino.setparams(origem.getparams())
                    silencio = bytes(origem.getframerate() * origem.getsampwidth() // 2)
                    destino.writeframes(silencio + origem.readframes(origem.getnframes()) + silencio)
                return _conciliar_leituras(primeira, reconhecer(acolchoada))
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError,
                AttributeError, wave.Error, EOFError) as exc:
            raise EscutaIndisponivel("Falha no reconhecimento local") from exc
