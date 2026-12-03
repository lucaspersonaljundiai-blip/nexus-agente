"""Banco SQLite: histórico de conversa, mensagens já processadas, interessados, chamados, pausas."""
import sqlite3
import time
from contextlib import contextmanager

from . import config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS mensagens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telefone TEXT NOT NULL,
    papel TEXT NOT NULL,           -- user | assistant
    texto TEXT NOT NULL,
    criado_em REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_tel ON mensagens(telefone, id);
CREATE TABLE IF NOT EXISTS processadas (
    wamid TEXT PRIMARY KEY,
    criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS contatos (
    telefone TEXT PRIMARY KEY,
    nome TEXT,
    pausado_ate REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS interessados (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telefone TEXT NOT NULL,
    nome TEXT,
    plano TEXT,
    observacao TEXT,
    criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agendamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telefone TEXT NOT NULL,
    nome TEXT,
    tipo TEXT NOT NULL,
    inicio TEXT NOT NULL,
    evento_id TEXT,
    criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS gastos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entrada INTEGER, saida INTEGER, usd REAL, criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS estado (chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS comentarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comentario_id TEXT, autor TEXT, texto TEXT, acao TEXT, resposta TEXT, criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chamados (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telefone TEXT NOT NULL,
    motivo TEXT,
    criado_em REAL NOT NULL
);
"""


@contextmanager
def conexao():
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def iniciar():
    with conexao() as con:
        con.executescript(ESQUEMA)


def marcar_processada(wamid: str) -> bool:
    """True se for a primeira vez que vemos essa mensagem (evita responder duas vezes)."""
    with conexao() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO processadas(wamid, criado_em) VALUES (?, ?)", (wamid, time.time())
        )
        con.execute("DELETE FROM processadas WHERE criado_em < ?", (time.time() - 7 * 86400,))
        return cur.rowcount == 1


def salvar_mensagem(telefone: str, papel: str, texto: str):
    with conexao() as con:
        con.execute(
            "INSERT INTO mensagens(telefone, papel, texto, criado_em) VALUES (?, ?, ?, ?)",
            (telefone, papel, texto, time.time()),
        )


def historico(telefone: str, limite: int) -> list[dict]:
    with conexao() as con:
        linhas = con.execute(
            "SELECT papel, texto FROM mensagens WHERE telefone=? ORDER BY id DESC LIMIT ?",
            (telefone, limite),
        ).fetchall()
    msgs = [{"role": l["papel"], "content": l["texto"]} for l in reversed(linhas)]
    # A API do Claude exige começar com 'user' e alternar papéis.
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    juntas: list[dict] = []
    for m in msgs:
        if juntas and juntas[-1]["role"] == m["role"]:
            juntas[-1]["content"] += "\n" + m["content"]
        else:
            juntas.append(dict(m))
    return juntas


def salvar_nome(telefone: str, nome: str):
    with conexao() as con:
        con.execute(
            "INSERT INTO contatos(telefone, nome) VALUES (?, ?) "
            "ON CONFLICT(telefone) DO UPDATE SET nome=COALESCE(contatos.nome, excluded.nome)",
            (telefone, nome),
        )


def pausar(telefone: str, horas: float):
    with conexao() as con:
        con.execute(
            "INSERT INTO contatos(telefone, pausado_ate) VALUES (?, ?) "
            "ON CONFLICT(telefone) DO UPDATE SET pausado_ate=excluded.pausado_ate",
            (telefone, time.time() + horas * 3600),
        )


def esta_pausado(telefone: str) -> bool:
    with conexao() as con:
        l = con.execute("SELECT pausado_ate FROM contatos WHERE telefone=?", (telefone,)).fetchone()
    return bool(l and (l["pausado_ate"] or 0) > time.time())


def registrar(tabela: str, **campos):
    assert tabela in {"interessados", "agendamentos", "chamados", "comentarios"}
    campos["criado_em"] = time.time()
    cols = ", ".join(campos)
    with conexao() as con:
        con.execute(
            f"INSERT INTO {tabela}({cols}) VALUES ({', '.join('?' * len(campos))})",
            tuple(campos.values()),
        )


def listar(tabela: str, limite: int = 200) -> list[dict]:
    assert tabela in {"interessados", "agendamentos", "chamados", "comentarios"}
    with conexao() as con:
        return [dict(l) for l in con.execute(
            f"SELECT * FROM {tabela} ORDER BY id DESC LIMIT ?", (limite,)
        ).fetchall()]


def pausados() -> list[dict]:
    with conexao() as con:
        return [dict(l) for l in con.execute(
            "SELECT * FROM contatos WHERE pausado_ate > ? ORDER BY pausado_ate", (time.time(),)
        ).fetchall()]


def registrar_gasto(entrada: int, saida: int, usd: float):
    with conexao() as con:
        con.execute("INSERT INTO gastos(entrada, saida, usd, criado_em) VALUES (?,?,?,?)",
                    (entrada, saida, usd, time.time()))


def gasto_total(desde: float = 0) -> float:
    with conexao() as con:
        l = con.execute("SELECT COALESCE(SUM(usd),0) AS t FROM gastos WHERE criado_em >= ?", (desde,)).fetchone()
    return float(l["t"])


def estado(chave: str, padrao: str | None = None) -> str | None:
    with conexao() as con:
        l = con.execute("SELECT valor FROM estado WHERE chave=?", (chave,)).fetchone()
    return l["valor"] if l else padrao


def definir_estado(chave: str, valor: str):
    with conexao() as con:
        con.execute("INSERT INTO estado(chave, valor) VALUES (?,?) "
                    "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor", (chave, valor))
