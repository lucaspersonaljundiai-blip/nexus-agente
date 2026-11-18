"""Persist authenticated WhatsApp events for one explicitly bound V8 test run."""
from contextlib import closing
from datetime import datetime
import hmac
import json
import re
import sqlite3
from urllib.parse import parse_qs

from nexus_integrado.nexus_adaptacao.integration_envelope import inspect_signed_webhook

from .v8_atendimento import normalizar
from .v8_entrega import _ID_META


_PHONE = re.compile(r"[1-9][0-9]{9,14}\Z")
_WABA = re.compile(r"[0-9]{5,40}\Z")
_REGISTRATION = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_LIMIT = 32_768
WEBHOOK_PATH = "/webhooks/whatsapp/v8"


def _provider_id(value):
    if not isinstance(value, str) or not _ID_META.fullmatch(value):
        raise ValueError("Identificador Meta inválido")
    return value


class EntradaWhatsApp:
    def __init__(self, caminho, *, sessao, conta, linha, paciente, medico, chave_meta,
                 inicio, fim):
        if (not _REGISTRATION.fullmatch(sessao) or not _WABA.fullmatch(conta)
                or not _WABA.fullmatch(linha) or not _PHONE.fullmatch(paciente)
                or not _PHONE.fullmatch(medico) or paciente == medico
                or not isinstance(chave_meta, bytes) or len(chave_meta) < 32
                or not all(isinstance(limite, datetime) and limite.utcoffset() is not None
                           for limite in (inicio, fim)) or inicio >= fim):
            raise ValueError("Vínculo explícito do teste V8 obrigatório")
        self.caminho = caminho
        self.sessao = sessao
        self.conta = conta
        self.linha = linha
        self.papeis = {paciente: "paciente", medico: "medico"}
        self.janela = (inicio.timestamp(), fim.timestamp())
        self._chave_meta = chave_meta
        with closing(sqlite3.connect(caminho)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS v8_entrada_vinculo (
                    sessao TEXT PRIMARY KEY, conta TEXT NOT NULL, linha TEXT NOT NULL,
                    paciente TEXT NOT NULL, medico TEXT NOT NULL, inicio REAL NOT NULL, fim REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v8_entrada_whatsapp (
                    ordem INTEGER PRIMARY KEY,
                    sessao TEXT NOT NULL, evento TEXT NOT NULL, classe TEXT NOT NULL,
                    papel TEXT NOT NULL, dados TEXT NOT NULL,
                    UNIQUE (sessao, evento, classe)
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            vinculo = (conta, linha, paciente, medico, *self.janela)
            db.execute("INSERT OR IGNORE INTO v8_entrada_vinculo VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (sessao, *vinculo))
            salvo = db.execute(
                "SELECT conta, linha, paciente, medico, inicio, fim FROM v8_entrada_vinculo WHERE sessao = ?",
                (sessao,),
            ).fetchone()
            if salvo != vinculo:
                raise ValueError("Sessão já vinculada a outros participantes")

    def _instante(self, item):
        valor = item.get("timestamp")
        if not isinstance(valor, str) or not re.fullmatch(r"[0-9]{1,12}", valor):
            raise ValueError("Horário do evento inválido")
        instante = int(valor)
        inicio, fim = self.janela
        return instante if inicio <= instante < fim else None

    def _mensagem(self, mensagem):
        if not isinstance(mensagem, dict):
            raise ValueError("Mensagem inválida")
        papel = self.papeis.get(mensagem.get("from"))
        if papel is None:
            return None
        instante = self._instante(mensagem)
        if instante is None:
            return None
        tipo = mensagem.get("type")
        dados = {"tipo": tipo, "instante": instante}
        contexto = mensagem.get("context")
        if contexto is not None:
            if not isinstance(contexto, dict):
                raise ValueError("Contexto inválido")
            dados["contexto"] = _provider_id(contexto.get("id"))
        if papel == "medico" and (not contexto or tipo not in ("text", "interactive")):
            return None
        if tipo == "text":
            texto = mensagem.get("text")
            texto = texto.get("body") if isinstance(texto, dict) else None
            if not isinstance(texto, str) or not 1 <= len(texto) <= 4096:
                raise ValueError("Texto inválido")
            dados["texto"] = texto
        elif tipo == "interactive":
            item = mensagem.get("interactive")
            if not isinstance(item, dict) or item.get("type") != "button_reply":
                return None
            botao = item.get("button_reply")
            if (not isinstance(botao, dict) or not isinstance(botao.get("id"), str)
                    or not 1 <= len(botao["id"]) <= 256 or not isinstance(botao.get("title"), str)
                    or not 1 <= len(botao["title"]) <= 20 or "contexto" not in dados):
                raise ValueError("Botão inválido")
            dados.update(botao=botao["id"], texto=botao["title"])
        elif tipo == "audio":
            audio = mensagem.get("audio")
            if (not isinstance(audio, dict) or not isinstance(audio.get("id"), str)
                    or not re.fullmatch(r"[0-9]{1,40}", audio["id"])
                    or not isinstance(audio.get("mime_type"), str)
                    or audio["mime_type"].partition(";")[0].strip().lower() != "audio/ogg"
                    or not isinstance(audio.get("sha256"), str)
                    or not re.fullmatch(r"[A-Fa-f0-9]{64}|[A-Za-z0-9+/]{43}=", audio["sha256"])):
                raise ValueError("Nota de voz inválida")
            dados.update(midia=audio["id"], sha256=audio["sha256"])
        else:
            return None
        if papel == "medico" and normalizar(dados["texto"]) not in ("aprovar pedido", "recusar pedido"):
            return None
        return _provider_id(mensagem.get("id")), "mensagem", papel, dados

    def _recibo(self, recibo):
        if not isinstance(recibo, dict):
            raise ValueError("Recibo inválido")
        papel = self.papeis.get(recibo.get("recipient_id"))
        estado = recibo.get("status")
        if papel is None or estado not in ("delivered", "read", "failed"):
            return None
        if self._instante(recibo) is None:
            return None
        return _provider_id(recibo.get("id")), estado, papel, {}

    def receber(self, corpo, assinatura):
        """Acknowledge only after the filtered batch is stored atomically."""
        inspect_signed_webhook(corpo, assinatura, app_secret=self._chave_meta,
                               clinic_phone_ids={self.sessao: self.linha})
        eventos = []
        for entrada in json.loads(corpo)["entry"]:
            if entrada.get("id") != self.conta:
                raise PermissionError("Conta WhatsApp fora do teste")
            for mudanca in entrada["changes"]:
                valor = mudanca["value"]
                eventos.extend(self._mensagem(item) for item in valor.get("messages", []))
                eventos.extend(self._recibo(item) for item in valor.get("statuses", []))
        inseridos = 0
        with closing(sqlite3.connect(self.caminho)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for evento, classe, papel, dados in (item for item in eventos if item is not None):
                dados = json.dumps(dados, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                resultado = db.execute(
                    "INSERT OR IGNORE INTO v8_entrada_whatsapp "
                    "(sessao, evento, classe, papel, dados) VALUES (?, ?, ?, ?, ?)",
                    (self.sessao, evento, classe, papel, dados),
                )
                if resultado.rowcount:
                    inseridos += 1
                    continue
                salvo = db.execute(
                    "SELECT papel, dados FROM v8_entrada_whatsapp "
                    "WHERE sessao = ? AND evento = ? AND classe = ?",
                    (self.sessao, evento, classe),
                ).fetchone()
                if salvo != (papel, dados):
                    raise ValueError("Evento reenviado com conteúdo diferente")
        return inseridos

    def receber_medico(self, corpo, assinatura):
        """Route a doctor's batch from the existing private test callback."""
        remetentes = set()
        for entrada in json.loads(corpo)['entry']:
            for mudanca in entrada['changes']:
                valor = mudanca['value']
                remetentes.update(item.get('from') for item in valor.get('messages', ()))
                remetentes.update(item.get('recipient_id') for item in valor.get('statuses', ()))
        if not remetentes or any(self.papeis.get(numero) != 'medico' for numero in remetentes):
            return False
        self.receber(corpo, assinatura)
        return True


def aplicacao_teste(entrada, *, host, token_verificacao):
    """Build the dedicated test endpoint with no automatic public mount."""
    if (not isinstance(entrada, EntradaWhatsApp) or not re.fullmatch(r"[a-z0-9.-]{1,253}", host)
            or not re.fullmatch(r"[A-Za-z0-9_.~-]{32,128}", token_verificacao)):
        raise ValueError("Configuração explícita do receptor de teste obrigatória")

    def responder(iniciar, status, corpo):
        iniciar(status, [("Content-Type", "text/plain; charset=ascii"),
                         ("Content-Length", str(len(corpo))), ("Cache-Control", "no-store")])
        return [corpo]

    def application(env, iniciar):
        if (env.get("PATH_INFO") != WEBHOOK_PATH or env.get("HTTP_HOST") != host
                or env.get("wsgi.url_scheme") != "https"):
            return responder(iniciar, "404 Not Found", b"NOT_FOUND")
        metodo = env.get("REQUEST_METHOD")
        try:
            if env.get("HTTP_TRANSFER_ENCODING"):
                raise ValueError("Transferência não suportada")
            consulta = env.get("QUERY_STRING", "")
            tamanho = env.get("CONTENT_LENGTH", "")
            if metodo == "GET":
                if len(consulta) > 1024 or tamanho not in ("", "0"):
                    raise ValueError("Consulta inválida")
                dados = parse_qs(consulta, strict_parsing=True, max_num_fields=3)
                token, = dados["hub.verify_token"]
                desafio, = dados["hub.challenge"]
                if (dados.get("hub.mode") != ["subscribe"] or not token.isascii()
                        or not hmac.compare_digest(token, token_verificacao)
                        or not re.fullmatch(r"[0-9]{1,256}", desafio)):
                    raise PermissionError("Verificação recusada")
                return responder(iniciar, "200 OK", desafio.encode("ascii"))
            if metodo != "POST":
                return responder(iniciar, "405 Method Not Allowed", b"METHOD_DENIED")
            if (consulta or env.get("CONTENT_TYPE", "").lower() not in
                    ("application/json", "application/json; charset=utf-8")
                    or not re.fullmatch(r"[0-9]{1,5}", tamanho) or not 1 <= int(tamanho) <= _LIMIT):
                raise ValueError("Requisição inválida")
            corpo = env["wsgi.input"].read(int(tamanho))
            if len(corpo) != int(tamanho):
                raise ValueError("Corpo incompleto")
            entrada.receber(corpo, env.get("HTTP_X_HUB_SIGNATURE_256", ""))
        except (KeyError, TypeError, ValueError, PermissionError):
            return responder(iniciar, "403 Forbidden", b"DENIED")
        except (OSError, sqlite3.Error):
            return responder(iniciar, "503 Service Unavailable", b"NOT_COMMITTED")
        return responder(iniciar, "200 OK", b"EVENT_COMMITTED")

    return application
