"""Narra o texto do atendimento com as gravações da NIA e síntese local em português."""
from functools import lru_cache
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock
import wave

from .v7_reviewed_media import load_audio_release

RAIZ = Path(__file__).resolve().parents[1]
TRAVA_MODELO = Lock()


@lru_cache(maxsize=1)
def gravacoes():
    audios = load_audio_release(RAIZ)
    manifesto = json.loads((RAIZ / "docs/V7_AUDIO_EDITED_RELEASE.json").read_text(encoding="utf-8"))
    por_texto = {item["automatic_transcript"]: audios[item["stage"]].data
                 for item in manifesto["assets"] if item["stage"] in audios}
    return por_texto, audios["conversation_end"].data


def converter(dados, entrada, saida):
    comando = ["ffmpeg", "-nostdin", "-v", "error", "-f", entrada, "-i", "pipe:0", "-ac", "1"]
    if saida == "ogg":
        comando += ["-ar", "48000", "-c:a", "libopus", "-application", "voip", "-b:a", "32k"]
    else:
        comando += ["-ar", "24000", "-c:a", "pcm_s16le"]
    return subprocess.run(comando + ["-f", saida, "pipe:1"], input=dados,
                          capture_output=True, check=True, timeout=90).stdout


@lru_cache(maxsize=1)
def carregar_modelo(pasta, dispositivo):
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    modelo = ChatterboxMultilingualTTS.from_local(pasta, device=dispositivo)
    _, referencia = gravacoes()
    with NamedTemporaryFile(suffix=".wav") as amostra:
        amostra.write(converter(referencia, "mp3", "wav"))
        amostra.flush()
        modelo.prepare_conditionals(amostra.name, exaggeration=0.4)
    return modelo


def trechos(fala, limite=160):
    """Separa pausas naturais e limita cada inferência, preservando todas as palavras."""
    trecho = ""
    for palavra in fala.split():
        if trecho and len(trecho) + len(palavra) + 1 > limite:
            yield trecho
            trecho = ""
        trecho = (trecho + " " + palavra).strip()
        if re.search(r"[.!?]$", palavra):
            yield trecho
            trecho = ""
    if trecho:
        yield trecho


def numeros_por_extenso(fala):
    """Expande dias, horas, minutos e anos escritos pelo atendimento antes da narração."""
    from num2words import num2words

    def expandir(ocorrencia):
        palavra = num2words(int(ocorrencia.group()), lang="pt_BR")
        if fala[ocorrencia.end():].startswith(" horas"):
            palavra = re.sub(r"\bum$", "uma", palavra)
            palavra = re.sub(r"\bdois$", "duas", palavra)
        return palavra

    return re.sub(r"(?<![\w.,])\d{1,4}(?![\w]|[.,]\d)", expandir, fala)


def sintetizar(fala):
    if not isinstance(fala, str) or not fala.strip() or "\0" in fala:
        raise ValueError("Fala vazia ou inválida")
    fala = fala.strip()
    originais, _ = gravacoes()
    if fala in originais:
        return converter(originais[fala], "mp3", "ogg")
    pasta = os.environ.get("NEXUS_V8_MODELO_VOZ")
    if not pasta:
        raise RuntimeError("O modelo de voz da NIA precisa estar instalado para narrar uma fala nova")
    dispositivo = os.environ.get("NEXUS_V8_DISPOSITIVO_VOZ", "cpu")
    onda = BytesIO()
    with TRAVA_MODELO:
        modelo = carregar_modelo(pasta, dispositivo)
        with wave.open(onda, "wb") as arquivo:
            arquivo.setparams((1, 2, modelo.sr, 0, "NONE", ""))
            for i, trecho in enumerate(trechos(numeros_por_extenso(fala))):
                if i:
                    arquivo.writeframesraw(b"\0\0" * (modelo.sr // 6))
                forma = modelo.generate(trecho, language_id="pt", exaggeration=0.4, cfg_weight=0.35)
                amostras = forma.detach().cpu().flatten().clamp(-1, 1).mul(32767).round().short()
                arquivo.writeframesraw(amostras.numpy().astype("<i2", copy=False).tobytes())
    return converter(onda.getvalue(), "wav", "ogg")
