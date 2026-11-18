"""Narra o texto do atendimento com as gravações da NIA e síntese local em português."""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import textwrap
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
    return por_texto, audios["availability_lookup"].data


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
    from chatterbox.vc import ChatterboxVC
    from kokoro import KModel, KPipeline

    raiz = Path(pasta)
    modelo = KModel(repo_id="hexgrad/Kokoro-82M", config=str(raiz / "config.json"),
                    model=str(raiz / "kokoro-v1_0.pth")).to(dispositivo).eval()
    locucao = KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M", model=modelo)
    timbre = ChatterboxVC.from_local(raiz, device=dispositivo)
    _, referencia = gravacoes()
    with NamedTemporaryFile(suffix=".wav") as amostra:
        amostra.write(converter(referencia, "mp3", "wav"))
        amostra.flush()
        timbre.set_target_voice(amostra.name)
    return locucao, timbre


def trechos(fala, limite=160):
    """Separa pausas naturais e limita cada inferência, preservando todas as palavras."""
    atual = ""
    for frase in re.split(r"(?<=[.!?])\s+", " ".join(fala.split())):
        for parte in textwrap.wrap(frase, width=limite, break_long_words=False, break_on_hyphens=False):
            junto = f"{atual} {parte}".strip()
            if atual and len(junto) > limite:
                yield atual
                atual = parte
            else:
                atual = junto
    if atual:
        yield atual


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


def aplicar_timbre(timbre, entrada, trecho):
    """Usa o mesmo ruído inicial ao renderizar novamente uma fala no mesmo dispositivo."""
    import torch

    dispositivo = torch.device(timbre.device)
    semente = int.from_bytes(sha256(trecho.encode()).digest()[:8], "little")
    gpus = [dispositivo.index if dispositivo.index is not None else torch.cuda.current_device()] if dispositivo.type == "cuda" else []
    with torch.random.fork_rng(devices=gpus):
        torch.random.default_generator.manual_seed(semente)
        if gpus:
            torch.cuda.default_generators[gpus[0]].manual_seed(semente)
        return timbre.generate(entrada)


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
        locucao, timbre = carregar_modelo(pasta, dispositivo)
        with wave.open(onda, "wb") as arquivo:
            arquivo.setparams((1, 2, timbre.sr, 0, "NONE", ""))
            for i, trecho in enumerate(trechos(numeros_por_extenso(fala))):
                if i:
                    arquivo.writeframesraw(b"\0\0" * (timbre.sr // 6))
                entrada = BytesIO()
                with wave.open(entrada, "wb") as temporario:
                    temporario.setparams((1, 2, 24000, 0, "NONE", ""))
                    voz_base = str(Path(pasta) / "voices" / "pf_dora.pt")
                    for parte in locucao(trecho, voice=voz_base, speed=0.97):
                        base = parte.audio.detach().cpu().numpy()
                        temporario.writeframes((base.clip(-1, 1) * 32767).round().astype("<i2").tobytes())
                entrada.seek(0)
                forma = aplicar_timbre(timbre, entrada, trecho)
                amostras = forma.detach().cpu().flatten().clamp(-1, 1).mul(32767).round().short()
                arquivo.writeframesraw(amostras.numpy().astype("<i2", copy=False).tobytes())
    return converter(onda.getvalue(), "wav", "ogg")
