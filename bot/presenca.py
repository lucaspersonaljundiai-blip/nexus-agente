"""Presença (check-in) de alunos no estúdio.

Registro de chegada por aluno e por dia. Origem: 'aluno' (check-in pelo próprio
aluno) ou 'dono' (lançado por você no painel). Uma presença por aluno por dia.
"""
from __future__ import annotations

from datetime import date, datetime

from . import db


def _tabela() -> None:
    with db.conexao() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS presencas (
            telefone TEXT NOT NULL,
            data TEXT NOT NULL,
            origem TEXT NOT NULL CHECK(origem IN ('aluno','dono')),
            criado_em TEXT NOT NULL,
            PRIMARY KEY(telefone, data))""")


def registrar(telefone: str, origem: str, dia: date | None = None,
              agora: datetime | None = None) -> bool:
    """Registra a chegada. True se nova; False se já havia presença no dia."""
    if origem not in ("aluno", "dono"):
        raise ValueError("origem inválida")
    _tabela()
    dia = dia or date.today()
    agora = agora or datetime.now()
    with db.conexao() as c:
        cur = c.execute("""INSERT OR IGNORE INTO presencas (telefone,data,origem,criado_em)
            VALUES (?,?,?,?)""", (telefone, dia.isoformat(), origem, agora.isoformat(timespec="seconds")))
        return cur.rowcount == 1


def datas_presentes(telefone: str) -> list[date]:
    _tabela()
    with db.conexao() as c:
        linhas = c.execute("SELECT data FROM presencas WHERE telefone=? ORDER BY data", (telefone,)).fetchall()
    return [date.fromisoformat(d) for (d,) in linhas]
