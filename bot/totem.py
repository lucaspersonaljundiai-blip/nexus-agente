"""Totem do tablet: agenda do dia (Next Fit), consulta do aluno por CPF e Pix.

A API do Next Fit é somente leitura (só GET). Por isso o totem mostra a agenda,
as aulas do aluno e as mensalidades em aberto, e o agendamento em si continua
no app Next Fit (o totem mostra um QR Code que abre o app).
"""
import os
import re
import unicodedata
from datetime import date, datetime, timedelta

import httpx

NEXTFIT_URL = os.getenv("NEXTFIT_URL", "https://integracao.nextfit.com.br").rstrip("/")
NEXTFIT_API_KEY = os.getenv("NEXTFIT_API_KEY", "").strip()
NEXTFIT_VERSAO = os.getenv("NEXTFIT_API_VERSION", "1").strip() or "1"
NEXTFIT_LINK_APP = os.getenv("NEXTFIT_LINK_APP", "https://nextfit.com.br/app")
TOTEM_TOKEN = os.getenv("TOTEM_TOKEN", "").strip()
PIX_CHAVE = os.getenv("PIX_CHAVE", "").strip()
PIX_NOME = os.getenv("PIX_NOME", "TIME SANGUINO").strip()
PIX_CIDADE = os.getenv("PIX_CIDADE", "JUNDIAI").strip()

PLANOS = [
    {"nome": "5x por semana — anual", "valor": 195.0},
    {"nome": "5x por semana — mensal", "valor": 250.0},
    {"nome": "3x por semana — anual", "valor": 175.0},
    {"nome": "3x por semana — mensal", "valor": 215.0},
    {"nome": "2x por semana — anual", "valor": 149.0},
    {"nome": "2x por semana — mensal", "valor": 175.0},
]
PRODUTOS_PADRAO = [{"nome": "Camiseta dry fit", "valor": 75.0, "detalhe": "Baby look, tapa-bumbum ou tradicional"}]


# ---------------- Pix (BR Code estático, padrão do Banco Central) ----------------
def _campo(id_: str, valor: str) -> str:
    return f"{id_}{len(valor):02d}{valor}"


def _limpo(txt: str, n: int) -> str:
    t = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9 ]", "", t).upper()[:n]


def _crc16(dados: str) -> str:
    crc = 0xFFFF
    for b in dados.encode():
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def pix_copia_e_cola(valor: float, descricao: str = "", chave: str = "", nome: str = "", cidade: str = "") -> str:
    chave = chave or PIX_CHAVE
    if not chave:
        raise ValueError("PIX_CHAVE não configurada")
    conta = _campo("00", "br.gov.bcb.pix") + _campo("01", chave)
    if descricao:
        conta += _campo("02", _limpo(descricao, 40))
    txid = _limpo(descricao, 25).replace(" ", "") or "TOTEM"
    corpo = (
        _campo("00", "01")
        + _campo("26", conta)
        + _campo("52", "0000")
        + _campo("53", "986")
        + (_campo("54", f"{valor:.2f}") if valor and valor > 0 else "")
        + _campo("58", "BR")
        + _campo("59", _limpo(nome or PIX_NOME, 25))
        + _campo("60", _limpo(cidade or PIX_CIDADE, 15))
        + _campo("62", _campo("05", txid))
        + "6304"
    )
    return corpo + _crc16(corpo)


# ---------------- Next Fit (somente leitura) ----------------
def nextfit_ativo() -> bool:
    return bool(NEXTFIT_API_KEY)


async def _get(caminho: str, params: dict) -> list:
    itens, skip = [], 0
    async with httpx.AsyncClient(timeout=20) as c:
        for _ in range(20):
            r = await c.get(
                f"{NEXTFIT_URL}/api/v{NEXTFIT_VERSAO}/{caminho}",
                params={**params, "Skip": skip, "Take": 50},
                headers={"X-Api-Key": NEXTFIT_API_KEY, "Accept": "application/json"},
            )
            r.raise_for_status()
            d = r.json()
            itens += d.get("items") or []
            if not d.get("temProximaPagina"):
                break
            skip += 50
    return itens


ATIVOS = {"Reservado", "Presente"}


def _hora(s: str) -> str:
    try:
        return datetime.fromisoformat(s.replace("Z", "")).strftime("%H:%M")
    except Exception:
        return (s or "")[11:16]


async def agenda_dia(dia: date | None = None) -> list[dict]:
    dia = dia or date.today()
    itens = await _get("Agenda", {"DataInicial": dia.isoformat(), "DataFinal": (dia + timedelta(days=1)).isoformat()})
    horarios = {}
    for a in itens:
        h = _hora(a.get("dataInicial", ""))
        if not h or not (a.get("dataInicial", "")[:10] == dia.isoformat()):
            continue
        qtd = sum(1 for p in (a.get("participantes") or []) if p.get("status") in ATIVOS)
        horarios[h] = horarios.get(h, 0) + qtd
    return [{"hora": h, "alunos": n} for h, n in sorted(horarios.items())]


async def aluno_por_cpf(cpf: str) -> dict | None:
    cpf = re.sub(r"\D", "", cpf)
    if len(cpf) != 11:
        return None
    pessoas = await _get("Pessoa/GetClientes", {"Cpf": cpf})
    if not pessoas:
        return None
    p = pessoas[0]
    hoje = date.today()
    agendas = await _get("Agenda", {"DataInicial": hoje.isoformat(), "DataFinal": (hoje + timedelta(days=7)).isoformat()})
    aulas = []
    for a in agendas:
        for part in a.get("participantes") or []:
            if part.get("codigoCliente") == p["id"] and part.get("status") in ATIVOS:
                ini = a.get("dataInicial", "")
                try:
                    dt = datetime.fromisoformat(ini.replace("Z", ""))
                    aulas.append({"quando": dt.strftime("%d/%m %H:%M"), "ordem": ini})
                except Exception:
                    pass
    aulas.sort(key=lambda x: x["ordem"])
    contas = await _get("ContaReceber", {"CodigoCliente": p["id"], "Status": "Aberto"})
    abertas = []
    for c in contas:
        venc = (c.get("dataVencimento") or "")[:10]
        if venc and venc <= (hoje + timedelta(days=10)).isoformat():
            abertas.append({"descricao": c.get("descricao") or "Mensalidade", "valor": float(c.get("valor") or 0),
                            "vencimento": f"{venc[8:10]}/{venc[5:7]}", "vencida": venc < hoje.isoformat()})
    abertas.sort(key=lambda x: x["vencimento"])
    return {"nome": (p.get("nome") or "").split(" ")[0].title(), "aulas": [a["quando"] for a in aulas[:6]], "contas": abertas}


# ---------------- Conversa por voz no totem ----------------
import time as _time

VOZ_REGRAS = """

VOCÊ ESTÁ FALANDO EM VOZ ALTA, no totem (tablet) dentro do estúdio, com alguém que está na
sua frente. Regras de fala:
- Respostas curtas: 1 a 3 frases, como numa conversa falada. Nada de listas, emojis, asteriscos,
  links ou formatação: tudo que você escrever será lido em voz alta.
- Escreva números e horários do jeito que se fala ("cento e setenta e cinco reais", "seis e meia").
- Não peça CPF nem dados pessoais. Se a pessoa quiser se matricular, diga que o professor Lucas
  está ali no estúdio e pode fechar com ela, ou que ela pode pagar pelo Pix na tela do totem.
- Para agendar aula: pelo app Next Fit (QR Code na tela do totem).
"""

_uso_ip: dict[str, list[float]] = {}


def limite_ok(ip: str, max_por_hora: int = 120) -> bool:
    agora = _time.time()
    lst = [t for t in _uso_ip.get(ip, []) if agora - t < 3600]
    if len(lst) >= max_por_hora:
        _uso_ip[ip] = lst
        return False
    lst.append(agora)
    _uso_ip[ip] = lst
    return True


async def conversar(historico: list[dict]) -> str:
    from . import config, ia
    msgs = []
    for m in historico[-16:]:
        papel = "assistant" if m.get("papel") == "lara" else "user"
        texto = str(m.get("texto", ""))[:600].strip()
        if not texto:
            continue
        if msgs and msgs[-1]["role"] == papel:
            msgs[-1]["content"] += " " + texto
        else:
            msgs.append({"role": papel, "content": texto})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    if not msgs or msgs[-1]["role"] != "user":
        return ""
    r = await ia.cliente().messages.create(
        model=config.MODELO, max_tokens=300,
        system=ia.prompt_sistema(None) + VOZ_REGRAS, messages=msgs,
    )
    try:
        await ia._contabilizar(r)
    except Exception:
        pass
    return "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip()
