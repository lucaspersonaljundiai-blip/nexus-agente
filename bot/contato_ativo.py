"""Contato ativo da Lara: falta de semana inteira e lembretes de pagamento.

Regras (ver docs/specs/contato-ativo.md):
- Semana de avaliação: segunda a sexta, fecha na sexta às 21h.
- Falta: aluno com aula prevista na semana e nenhuma presença nela.
- Pagamento: lembrete 3 dias antes do vencimento, aviso no dia, cobrança
  depois (COBRANCA_DIAS_APOS). Nada é proposto se o pagamento já foi feito.

O envio só acontece com CONTATO_ATIVO_ENVIO=1. Com a chave desligada, as
mensagens ficam como propostas registradas, sem sair.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from . import config, db, whatsapp

log = logging.getLogger("contato_ativo")

FECHAMENTO = time(21, 0)   # sexta-feira, 21h
LEMBRETE_ANTES_DIAS = 3


def inicio_semana(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


def semana_fechada(agora: datetime) -> bool:
    """A semana de `agora` já fechou? (fecha na sexta 21h)."""
    sexta = inicio_semana(agora.date()) + timedelta(days=4)
    return agora >= datetime.combine(sexta, FECHAMENTO)


def faltou_semana(datas_previstas: list[date], datas_presentes: list[date], semana: date) -> bool:
    """True se o aluno tinha aula prevista de seg a sex da semana e não compareceu a nenhuma."""
    inicio = inicio_semana(semana)
    fim = inicio + timedelta(days=4)
    previstas = [d for d in datas_previstas if inicio <= d <= fim]
    presentes = [d for d in datas_presentes if inicio <= d <= fim]
    return bool(previstas) and not presentes


def acoes_pagamento(vencimento: date, hoje: date, pago: bool,
                    dias_cobranca: tuple[int, ...] = config.COBRANCA_DIAS_APOS) -> list[str]:
    """Ações de cobrança que valem hoje para uma conta. Vazio se já paga."""
    if pago:
        return []
    acoes = []
    if hoje == vencimento - timedelta(days=LEMBRETE_ANTES_DIAS):
        acoes.append("lembrete")
    if hoje == vencimento:
        acoes.append("aviso")
    for n, dias in enumerate(dias_cobranca, start=1):
        if hoje == vencimento + timedelta(days=dias):
            acoes.append(f"cobranca_{n}")
    return acoes


# ---------- propostas (fila com chave de envio) ----------

def _tabela() -> None:
    with db.conexao() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS contato_ativo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telefone TEXT NOT NULL,
            tipo TEXT NOT NULL,
            texto TEXT NOT NULL,
            chave TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL,            -- proposta | enviada | erro
            criada_em TEXT NOT NULL,
            enviada_em TEXT)""")


def propor(telefone: str, tipo: str, texto: str, chave: str) -> bool:
    """Registra uma proposta. Idempotente pela chave (não duplica envio). True se nova."""
    _tabela()
    with db.conexao() as c:
        cur = c.execute("""INSERT OR IGNORE INTO contato_ativo
            (telefone,tipo,texto,chave,status,criada_em) VALUES (?,?,?,?, 'proposta', ?)""",
            (telefone, tipo, texto, chave, datetime.now().isoformat(timespec="seconds")))
        return cur.rowcount == 1


async def enviar_pendentes() -> int:
    """Envia propostas pendentes SOMENTE com CONTATO_ATIVO_ENVIO=1. Retorna quantas saíram."""
    _tabela()
    if not config.CONTATO_ATIVO_ENVIO:
        return 0
    with db.conexao() as c:
        linhas = c.execute("SELECT id,telefone,texto FROM contato_ativo WHERE status='proposta' ORDER BY id").fetchall()
    enviadas = 0
    for id_, telefone, texto in linhas:
        try:
            await whatsapp.enviar_texto(telefone, texto)
            status = "enviada"
            enviadas += 1
        except Exception:
            log.exception("Falha ao enviar contato ativo %s", id_)
            status = "erro"
        with db.conexao() as c:
            c.execute("UPDATE contato_ativo SET status=?, enviada_em=? WHERE id=?",
                      (status, datetime.now().isoformat(timespec="seconds"), id_))
    return enviadas
