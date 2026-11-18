"""Fila persistente de entrega por sessão para o ensaio V8.

O receptor fornece somente estados validados do webhook da Meta, vinculados
à linha e ao destinatário desta sessão. O armazenamento de ensaio usa SQLite.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import json
import re
import sqlite3

from nexus_integrado.nexus_adaptacao.integration_envelope import inspect_signed_webhook

from .v8_atendimento import Mensagem, normalizar
from .v8_escuta import EscutaIndisponivel
from .v8_voz import sintetizar

_ID_META = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")


@dataclass(frozen=True)
class Envio:
    posicao: int
    mensagem: Mensagem


class Entrega:
    def __init__(self, caminho, *, sessao, linha, destinatario):
        self.caminho = caminho
        self.sessao = sessao
        self.identidade = (linha, destinatario)
        with self.conexao() as banco:
            banco.executescript("""
                CREATE TABLE IF NOT EXISTS v8_sessoes (
                    sessao TEXT PRIMARY KEY, linha TEXT NOT NULL, destinatario TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v8_envios (
                    sessao TEXT NOT NULL, posicao INTEGER NOT NULL,
                    evento TEXT NOT NULL, indice INTEGER NOT NULL,
                    canal TEXT NOT NULL, conteudo TEXT NOT NULL,
                    estado TEXT NOT NULL DEFAULT 'pendente', provedor TEXT,
                    PRIMARY KEY (sessao, posicao),
                    UNIQUE (sessao, evento, indice), UNIQUE (sessao, provedor)
                );
                CREATE TABLE IF NOT EXISTS v8_revisoes_medicas (
                    pedido TEXT PRIMARY KEY, paciente_sessao TEXT NOT NULL,
                    medico_sessao TEXT NOT NULL, medico TEXT NOT NULL, horario TEXT NOT NULL,
                    decisao TEXT, evento TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS v8_briefings (
                    sessao TEXT PRIMARY KEY, pedido TEXT NOT NULL UNIQUE, horario TEXT NOT NULL,
                    inicio REAL NOT NULL, fim REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v8_recibos (
                    sessao TEXT NOT NULL, provedor TEXT NOT NULL, estado TEXT NOT NULL,
                    PRIMARY KEY (sessao, provedor, estado)
                );
            """)
            with banco:
                banco.execute("INSERT OR IGNORE INTO v8_sessoes VALUES (?, ?, ?)",
                              (self.sessao, *self.identidade))
                origem = banco.execute(
                    "SELECT linha, destinatario FROM v8_sessoes WHERE sessao = ?",
                    (self.sessao,),
                ).fetchone()
                if origem != self.identidade:
                    raise ValueError("Sessão vinculada a outro destinatário ou linha")

    def conexao(self):
        return closing(sqlite3.connect(self.caminho))

    def enfileirar(self, evento, mensagens):
        """Um lote por evento de origem, mantendo a ordem dada pelo atendimento."""
        with self.conexao() as banco, banco:
            banco.execute("BEGIN IMMEDIATE")
            self._guardar_lote(banco, self.sessao, evento, mensagens)

    @staticmethod
    def _guardar_lote(banco, sessao, evento, mensagens):
        itens = [(m.canal, json.dumps([m.texto, m.opcoes], ensure_ascii=False))
                 for m in mensagens]
        if any(canal not in ("audio", "texto") for canal, _ in itens):
            raise ValueError("Canal não suportado")
        existente = banco.execute(
            "SELECT canal, conteudo FROM v8_envios WHERE sessao = ? AND evento = ? ORDER BY indice",
            (sessao, evento),
        ).fetchall()
        if existente:
            if existente != itens:
                raise ValueError("Evento já registrado com outro conteúdo")
            return
        ultima = banco.execute(
            "SELECT COALESCE(MAX(posicao), 0) FROM v8_envios WHERE sessao = ?", (sessao,),
        ).fetchone()[0]
        banco.executemany(
            "INSERT INTO v8_envios (sessao, posicao, evento, indice, canal, conteudo) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(sessao, ultima + i + 1, evento, i, canal, conteudo)
             for i, (canal, conteudo) in enumerate(itens)],
        )

    def reservar_envio(self, *, agora=None):
        """Marca o próximo envio antes da chamada externa. Resultados incertos ficam retidos."""
        agora = agora if agora is not None else datetime.now(timezone.utc)
        if agora.utcoffset() is None:
            raise ValueError("A hora da entrega precisa incluir o fuso")
        with self.conexao() as banco, banco:
            banco.execute("BEGIN IMMEDIATE")
            janela = banco.execute(
                "SELECT inicio, fim FROM v8_briefings WHERE sessao = ?", (self.sessao,),
            ).fetchone()
            if janela and not janela[0] <= agora.timestamp() < janela[1]:
                return None
            proximo = banco.execute(
                "SELECT posicao, canal, conteudo, estado FROM v8_envios "
                "WHERE sessao = ? AND estado <> 'concluido' ORDER BY posicao LIMIT 1",
                (self.sessao,),
            ).fetchone()
            if proximo is None or proximo[3] != "pendente":
                return None
            posicao, canal, conteudo, _ = proximo
            fala, opcoes = json.loads(conteudo)
            banco.execute("UPDATE v8_envios SET estado = 'reservado' WHERE sessao = ? AND posicao = ?",
                          (self.sessao, posicao))
            return Envio(posicao, Mensagem(canal, fala, tuple(opcoes)))

    def aceito(self, posicao, provedor):
        if not isinstance(provedor, str) or not _ID_META.fullmatch(provedor):
            raise ValueError("Identificador da mensagem ausente")
        with self.conexao() as banco, banco:
            alterados = banco.execute(
                "UPDATE v8_envios SET estado = 'aguardando', provedor = ? "
                "WHERE sessao = ? AND posicao = ? AND estado = 'reservado'",
                (provedor, self.sessao, posicao),
            ).rowcount
            if not alterados:
                raise ValueError("Envio sem reserva")
            self._aplicar_recibo(banco, provedor)

    def despachar_proximo(self, *, enviar_audio, enviar_texto, agora=None):
        """Os transportes recebem o destinatário e devolvem o ID da mensagem."""
        envio = self.reservar_envio(agora=agora)
        if envio is None:
            return False
        mensagem = envio.mensagem
        destinatario = self.identidade[1]
        if mensagem.canal == "audio":
            try:
                audio = sintetizar(mensagem.texto)
            except Exception:
                # Só a síntese local foi tentada. Ainda é seguro repetir esta posição.
                with self.conexao() as banco, banco:
                    banco.execute("UPDATE v8_envios SET estado = 'pendente' WHERE sessao = ? "
                                  "AND posicao = ? AND estado = 'reservado'",
                                  (self.sessao, envio.posicao))
                raise
            provedor = enviar_audio(destinatario, audio)
        else:
            provedor = enviar_texto(destinatario, mensagem.texto, mensagem.opcoes)
        self.aceito(envio.posicao, provedor)
        return True

    def registrar_webhook(self, corpo, assinatura, *, chave_meta):
        """Aceita recibos assinados e aplicáveis à linha e ao destinatário da sessão."""
        linha, destinatario = self.identidade
        inspect_signed_webhook(corpo, assinatura, app_secret=chave_meta,
                               clinic_phone_ids={self.sessao: linha})
        recibos = set()
        for entrada in json.loads(corpo)["entry"]:
            for mudanca in entrada["changes"]:
                for status in mudanca["value"].get("statuses", ()):
                    if not isinstance(status, dict):
                        raise ValueError("Estado de entrega inválido")
                    if status.get("recipient_id") != destinatario:
                        continue
                    estado = status.get("status")
                    if estado not in ("delivered", "read", "failed"):
                        continue
                    provedor = status.get("id")
                    if not isinstance(provedor, str) or not _ID_META.fullmatch(provedor):
                        raise ValueError("Identificador da mensagem ausente")
                    recibos.add((provedor, estado))
        with self.conexao() as banco, banco:
            banco.executemany("INSERT OR IGNORE INTO v8_recibos VALUES (?, ?, ?)",
                              [(self.sessao, provedor, estado) for provedor, estado in recibos])
            for provedor in {provedor for provedor, _ in recibos}:
                self._aplicar_recibo(banco, provedor)

    def solicitar_revisao_medica(self, atendimento, *, telefone_medico):
        """O adaptador fornece o contato do médico responsável cadastrado na clínica."""
        if atendimento.etapa != "aguardando_medico" or not atendimento.pedido_medico:
            raise ValueError("Pedido ainda não encaminhado pelo paciente")
        return self._solicitar_revisao(atendimento.pedido_medico, atendimento.escolha,
                                       atendimento.dados_do_pedido(), telefone_medico)

    def _solicitar_revisao(self, pedido, horario, resumo, telefone_medico):
        linha, paciente = self.identidade
        if not isinstance(telefone_medico, str) or not re.fullmatch(r"[0-9]{5,40}", telefone_medico) or telefone_medico == paciente:
            raise ValueError("Contato do médico inválido")
        revisao = Entrega(self.caminho, sessao=f"medico-{pedido}", linha=linha, destinatario=telefone_medico)
        dados = (self.sessao, revisao.sessao, telefone_medico, horario.isoformat())
        with self.conexao() as db, db:
            db.execute("INSERT OR IGNORE INTO v8_revisoes_medicas "
                       "(pedido, paciente_sessao, medico_sessao, medico, horario) VALUES (?, ?, ?, ?, ?)",
                       (pedido, *dados))
            salvo = db.execute("SELECT paciente_sessao, medico_sessao, medico, horario FROM v8_revisoes_medicas "
                               "WHERE pedido=?", (pedido,)).fetchone()
            if salvo != dados:
                raise ValueError("O pedido já está vinculado a outra revisão")
        revisao.enfileirar(pedido, [Mensagem("texto", "Pedido de consulta para sua avaliação. " +
                                            resumo, ("Aprovar pedido", "Recusar pedido"))])
        return revisao

    def receber_decisao_medica(self, atendimento, corpo, assinatura, *, chave_meta):
        """Consome a decisão explícita do médico em resposta à mensagem deste pedido."""
        linha, _ = self.identidade
        inspect_signed_webhook(corpo, assinatura, app_secret=chave_meta, clinic_phone_ids={self.sessao: linha})
        pedido = atendimento.pedido_medico
        if atendimento.etapa != "aguardando_medico" or not pedido:
            return []
        with self.conexao() as db, db:
            db.execute("BEGIN IMMEDIATE")
            registro = db.execute(
                "SELECT r.medico, e.provedor, r.decisao FROM v8_revisoes_medicas r JOIN v8_envios e "
                "ON e.sessao=r.medico_sessao AND e.evento=r.pedido AND e.indice=0 "
                "WHERE r.pedido=? AND r.paciente_sessao=? AND r.horario=? AND e.provedor IS NOT NULL",
                (pedido, self.sessao, atendimento.escolha.isoformat()),
            ).fetchone()
            if registro is None:
                return []
            medico, mensagem_enviada, decisao = registro
            respostas = []
            for entrada in json.loads(corpo)["entry"]:
                for mudanca in entrada["changes"]:
                    for msg in mudanca["value"].get("messages", []):
                        if not isinstance(msg, dict) or msg.get("from") != medico:
                            continue
                        contexto = msg.get("context")
                        if not isinstance(contexto, dict) or contexto.get("id") != mensagem_enviada:
                            continue
                        if msg.get("type") == "interactive":
                            escolha = msg.get("interactive") or {}
                            if not isinstance(escolha, dict) or escolha.get("type") != "button_reply":
                                continue
                            botao = escolha.get("button_reply")
                            texto = botao.get("title") if isinstance(botao, dict) else None
                        elif msg.get("type") == "text":
                            resposta = msg.get("text")
                            texto = resposta.get("body") if isinstance(resposta, dict) else None
                        else:
                            continue
                        evento = msg.get("id")
                        if not isinstance(evento, str) or not _ID_META.fullmatch(evento) or not isinstance(texto, str):
                            continue
                        op = normalizar(texto)
                        if op in ("aprovar pedido", "recusar pedido"):
                            respostas.append((op, evento))
            if not respostas or len({op for op, _ in respostas}) != 1:
                return []
            recebida, evento = respostas[0]
            if decisao is None:
                db.execute("UPDATE v8_revisoes_medicas SET decisao=?, evento=? WHERE pedido=?",
                           (recebida, evento, pedido))
                decisao = recebida
            elif decisao != recebida:
                return []
        return atendimento._aplicar_decisao_medica(
            pedido, decisao == "aprovar pedido",
            enfileirar=lambda mensagens: self.enfileirar("decisao-" + pedido, mensagens),
        )

    def comunicar_reserva_verificada(self, atendimento, horario):
        """Registra na mesma transação a confirmação do paciente e o briefing do médico."""
        pedido = atendimento.pedido_medico
        horario_registrado = horario.isoformat()
        with self.conexao() as banco:
            aprovacao = banco.execute(
                "SELECT medico FROM v8_revisoes_medicas WHERE pedido=? AND paciente_sessao=? "
                "AND horario=? AND decisao='aprovar pedido'", (pedido, self.sessao, horario_registrado),
            ).fetchone()
        if aprovacao is None:
            raise ValueError("Falta o aceite do médico para este pedido e horário")

        def registrar(mensagens):
            with self.conexao() as banco, banco:
                banco.execute("BEGIN IMMEDIATE")
                self._guardar_lote(banco, self.sessao, "reserva-" + pedido, mensagens)
                self._guardar_briefing(banco, pedido, atendimento.escolha, atendimento.respostas, aprovacao[0])

        return atendimento.reserva_verificada(horario, enfileirar=registrar)

    def _guardar_briefing(self, banco, pedido, horario, respostas, medico):
        sessao = f"briefing-{pedido}"
        if banco.execute("SELECT 1 FROM v8_briefings WHERE sessao=?", (sessao,)).fetchone():
            return
        exame = {"Sim": respostas.get("exam_kind") or "Tipo não informado",
                 "Não": "Não pretende apresentar", "Não sei": "Paciente ainda não sabe"}[respostas["exams"]]
        texto = (f"Briefing da consulta\nMotivo da consulta: {respostas['motive']}\n"
                 f"Tipo de consulta: {respostas['visit']}\nExames: {exame}")
        vinculo = (self.identidade[0], medico)
        banco.execute("INSERT OR IGNORE INTO v8_sessoes VALUES (?, ?, ?)", (sessao, *vinculo))
        if banco.execute(
            "SELECT linha, destinatario FROM v8_sessoes WHERE sessao=?", (sessao,),
        ).fetchone() != vinculo:
            raise ValueError("Briefing já vinculado a outro destinatário ou linha")
        banco.execute(
            "INSERT INTO v8_briefings VALUES (?, ?, ?, ?, ?)",
            (sessao, pedido, horario.isoformat(), (horario - timedelta(minutes=10)).timestamp(),
             horario.timestamp()),
        )
        self._guardar_lote(banco, sessao, pedido, [Mensagem("texto", texto)])

    def preparar_briefing_medico(self, atendimento, *, agora):
        """Recupera o briefing e inclui confirmações registradas antes do agendamento automático."""
        if agora.utcoffset() is None:
            raise ValueError("A hora da conferência precisa incluir o fuso")
        if atendimento.etapa != "concluido":
            return None
        horario = atendimento.escolha
        if not horario - timedelta(minutes=10) <= agora < horario:
            return None

        pedido = atendimento.pedido_medico
        with self.conexao() as banco, banco:
            banco.execute("BEGIN IMMEDIATE")
            registro = banco.execute(
                "SELECT r.medico FROM v8_revisoes_medicas r JOIN v8_envios e "
                "ON e.sessao=r.paciente_sessao AND e.evento=? AND e.indice=0 "
                "WHERE r.pedido=? AND r.paciente_sessao=? AND r.horario=? AND r.decisao='aprovar pedido'",
                ("reserva-" + pedido, pedido, self.sessao, horario.isoformat()),
            ).fetchone()
            if registro is None:
                return None
            self._guardar_briefing(banco, pedido, horario, atendimento.respostas, registro[0])
        return Entrega(self.caminho, sessao=f"briefing-{pedido}", linha=self.identidade[0],
                       destinatario=registro[0])

    def despachar_briefings(self, *, relogio, reserva_vigente, enviar_texto):
        """Executa um ciclo da fila desta linha e revalida a consulta antes do envio."""
        agora = relogio()
        if agora.utcoffset() is None:
            raise ValueError("A hora da entrega precisa incluir o fuso")
        instante = agora.timestamp()
        with self.conexao() as banco:
            prontos = banco.execute(
                "SELECT b.sessao, b.pedido, b.horario, s.destinatario FROM v8_briefings b "
                "JOIN v8_sessoes s ON s.sessao=b.sessao "
                "JOIN v8_envios e ON e.sessao=b.sessao AND e.evento=b.pedido "
                "WHERE s.linha=? AND e.estado='pendente' AND b.inicio<=? AND b.fim>? "
                "ORDER BY b.fim, b.sessao", (self.identidade[0], instante, instante),
            ).fetchall()
        enviados = 0
        for sessao, pedido, horario, medico in prontos:
            if reserva_vigente(pedido, datetime.fromisoformat(horario)) is not True:
                continue
            fila = Entrega(self.caminho, sessao=sessao, linha=self.identidade[0], destinatario=medico)
            enviados += fila.despachar_proximo(enviar_audio=None, enviar_texto=enviar_texto, agora=relogio())
        return enviados

    def receber_audio(self, corpo, assinatura, *, evento, chave_meta, atendimento, modelo, baixar_midia):
        """Processa uma nota do lote assinado no atendimento da própria sessão."""
        linha, paciente = self.identidade
        inspect_signed_webhook(corpo, assinatura, app_secret=chave_meta,
                               clinic_phone_ids={self.sessao: linha})
        if not isinstance(evento, str) or not _ID_META.fullmatch(evento):
            raise ValueError("Identificador de mensagem inválido")
        candidatas = [msg for entrada in json.loads(corpo)["entry"] for mudanca in entrada["changes"]
                      for msg in mudanca["value"].get("messages", [])
                      if isinstance(msg, dict) and msg.get("id") == evento and msg.get("from") == paciente
                      and msg.get("type") == "audio"]
        if not candidatas:
            return []
        if len(candidatas) != 1:
            raise ValueError("Mensagem repetida no mesmo lote")
        midia = candidatas[0]["audio"]
        if (not isinstance(midia, dict) or not re.fullmatch(r"[0-9]{1,40}", str(midia.get("id", "")))
                or str(midia.get("mime_type", "")).partition(";")[0].strip().lower() != "audio/ogg"):
            raise ValueError("Nota de voz inválida")
        resumo = midia.get("sha256")
        if not isinstance(resumo, str):
            raise ValueError("Mídia sem hash")
        try:
            esperado = (bytes.fromhex(resumo) if re.fullmatch(r"[0-9a-fA-F]{64}", resumo)
                        else base64.b64decode(resumo, validate=True))
        except ValueError as exc:
            raise ValueError("Hash da mídia inválido") from exc
        if len(esperado) != 32:
            raise ValueError("Hash da mídia inválido")

        def ler_bytes():
            try:
                conteudo = baixar_midia(str(midia["id"]))
            except OSError as exc:
                raise EscutaIndisponivel("Mídia temporariamente indisponível") from exc
            if not isinstance(conteudo, bytes) or hashlib.sha256(conteudo).digest() != esperado:
                raise EscutaIndisponivel("O áudio recebido diverge da mídia da mensagem")
            return conteudo

        return atendimento.receber_audio_triagem(evento, ler_bytes, modelo=modelo)

    def _aplicar_recibo(self, banco, provedor):
        estados = {linha[0] for linha in banco.execute(
            "SELECT estado FROM v8_recibos WHERE sessao = ? AND provedor = ?",
            (self.sessao, provedor),
        )}
        if not estados:
            return
        resultado = "concluido" if estados.intersection(("delivered", "read")) else "falhou"
        banco.execute("UPDATE v8_envios SET estado = ? WHERE sessao = ? AND provedor = ? "
                      "AND estado IN ('aguardando', 'falhou')", (resultado, self.sessao, provedor))
