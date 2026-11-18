"""Fluxo de preparação V8. Entradas de voz chegam já transcritas em português.

O adaptador deve vincular cada entrada à sessão/pergunta, deduplicar eventos
e aguardar entrega do áudio antes de liberar o texto correspondente. Este
módulo não autentica webhooks, consulta a Agenda nem grava reservas.
"""
from dataclasses import dataclass
from datetime import timedelta
import re
from threading import RLock
import unicodedata
from uuid import uuid4
from zoneinfo import ZoneInfo

from nexus_integrado.nexus_adaptacao.rules import available_options
from .v8_escuta import AudioIncompreensivel, EscutaIndisponivel, transcrever

FUSO = ZoneInfo("America/Sao_Paulo")
MESES = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
ETAPAS = ("motive", "visit", "exams", "exam_kind")
ROTULOS = {
    "motive": ("Avaliação", "Limpeza", "Revisão"),
    "visit": ("Primeira consulta", "Retorno"),
    "exams": ("Sim", "Não", "Não sei"),
    "exam_kind": ("Radiografia", "Tomografia", "Outro"),
    "modo": ("Por voz", "Por texto"),
}
FALAS = {
    "modo": "Você prefere conversar por voz ou por texto? Pode responder por áudio.",
    "motive": "Qual é o motivo da consulta?",
    "visit": "É sua primeira consulta ou um retorno?",
    "exams": "Você vai apresentar exames?",
    "exam_kind": "Qual exame você vai apresentar?",
}

# Frases completas para preservar negações e alternativas na fala espontânea.
FRASES_DA_TRIAGEM = {
    "modo": {"prefiro por voz": "Por voz", "quero falar": "Por voz",
             "prefiro por texto": "Por texto", "quero escrever": "Por texto"},
    "motive": {"quero uma avaliacao": "Avaliação", "quero uma limpeza": "Limpeza",
               "quero uma revisao": "Revisão"},
    "visit": {"e minha primeira consulta": "Primeira consulta", "e um retorno": "Retorno"},
    "exams": {"vou levar": "Sim", "vou levar exames": "Sim", "nao vou levar": "Não",
              "nao vou levar exames": "Não", "ainda nao sei": "Não sei"},
    "exam_kind": {"uma radiografia": "Radiografia", "uma tomografia": "Tomografia"},
}


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto.casefold())
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in texto if not unicodedata.combining(c))).split())


def data_falada(dia):
    return f"{dia.day} de {MESES[dia.month - 1]} de {dia.year}"


def hora_falada(horario):
    hora = horario.hour
    inicio = {0: "meia-noite", 1: "uma hora", 2: "duas horas", 12: "meio-dia"}.get(hora, f"{hora} horas")
    return inicio if not horario.minute else f"{inicio} e {horario.minute} minutos"


@dataclass(frozen=True)
class Mensagem:
    canal: str
    texto: str
    opcoes: tuple = ()


def par(fala, texto=None, opcoes=()):
    return [Mensagem("audio", fala), Mensagem("texto", texto or fala, tuple(opcoes))]


class Atendimento:
    def __init__(self, *, motivos=None, exames=None):
        self.opcoes = dict(ROTULOS)
        for etapa, catalogo in (("motive", motivos), ("exam_kind", exames)):
            if catalogo is None:
                continue
            if isinstance(catalogo, str):
                raise ValueError("O catálogo precisa conter uma sequência de opções")
            opcoes = tuple(catalogo)
            if not opcoes or any(not isinstance(o, str) or not normalizar(o) for o in opcoes):
                raise ValueError("O catálogo precisa conter opções identificáveis")
            if len({normalizar(o) for o in opcoes}) != len(opcoes):
                raise ValueError("Há opções indistinguíveis no catálogo")
            self.opcoes[etapa] = opcoes
        self.etapa = "aguardando_paciente"
        self.modo = None
        self.respostas = {}
        self.resposta_pendente = None
        self.horarios = ()
        self.escolha = None
        self.pedido_medico = None
        self.dia_atual = 0
        self._entrada_lock = RLock()
        self._vez = 0
        self._audios_recebidos = set()

    def _responder_modo(self, fala, texto=None, opcoes=()):
        modo = self.resposta_pendente if self.etapa == "modo" else self.modo
        if modo == "Por texto":
            return [Mensagem("texto", texto or fala, tuple(opcoes))]
        return par(fala, texto, opcoes)

    def perguntar(self):
        if self.resposta_pendente is not None:
            escolha = self.resposta_pendente
            if self.etapa == "exams":
                descricao = {"Sim": "Você informou que vai trazer exames.",
                             "Não": "Você informou que não vai trazer exames.",
                             "Não sei": "Você ainda não sabe se vai trazer exames."}[escolha]
            elif self.etapa == "modo":
                descricao = f"Você escolheu conversar {escolha.lower()}."
            else:
                descricao = f"A opção que você escolheu foi {escolha.lower()}."
            return self._responder_modo(
                descricao + " Diga confirmar ou trocar.",
                descricao + " Confirme ou troque sua escolha.",
                ("Confirmar", "Trocar"),
            )
        opcoes = self.opcoes[self.etapa]
        fala = FALAS[self.etapa]
        if self.etapa != "modo":
            fala += " " + ", ".join(opcoes) + "."
        return self._responder_modo(fala, FALAS[self.etapa], opcoes)

    def quadros(self):
        dias = sorted({h.date() for h in self.horarios})
        selecionados = [dias[self.dia_atual]] if self.modo == "Por voz" else dias
        mensagens = []
        for dia in selecionados:
            horas = [h for h in self.horarios if h.date() == dia]
            fala = f"Para {data_falada(dia)}, tenho " + ", ".join(hora_falada(h) for h in horas) + "."
            if self.modo == "Por voz":
                fala += " Diga o horário. Você também pode pedir outro dia ou repetir."
            opcoes = tuple(h.strftime("%d/%m/%Y %H:%M") for h in horas)
            quadro = dia.strftime("%d/%m/%Y") + "\n" + "\n".join(h.strftime("%H:%M") for h in horas)
            mensagens.extend(self._responder_modo(fala, quadro, opcoes))
        return mensagens

    def consultar_agenda(self, *, transporte, calendario, profissional, unidade,
                         pedido, servico, vagas, compromissos_locais, relogio):
        """Consulta um calendário vinculado e filtra apenas vagas cadastradas."""
        if self.etapa != "consulta_agenda":
            raise ValueError("A triagem precisa terminar antes da consulta")
        candidatas = [vaga for vaga in vagas if vaga.professional_id == profissional.professional_id
                      and vaga.unit_id == unidade and vaga.service_id == pedido.service_id]
        if not candidatas:
            return self.disponibilizar(())
        inicio = min(vaga.start for vaga in candidatas) - timedelta(minutes=servico.buffer_before_minutes)
        fim = max(vaga.end for vaga in candidatas)
        leitura = transporte.busy(calendario, profissional.professional_id, unidade, inicio, fim)
        if (leitura.calendar_id, leitura.professional_id, leitura.unit_id) != (
                calendario, profissional.professional_id, unidade) or not leitura.covers(inicio, fim):
            raise ValueError("A leitura não cobre a agenda e o período solicitados")
        agora = relogio()
        leitura.require_fresh(now=agora, max_age=timedelta(seconds=30))
        livres = available_options(pedido, servico, {profissional.professional_id: profissional},
                                   candidatas, (*compromissos_locais, *leitura.blockers), now=agora)
        return self.disponibilizar([vaga.start for vaga in livres])

    def disponibilizar(self, livres):
        """Recebe somente horários livres apurados pelo adaptador, com fuso."""
        if self.etapa != "consulta_agenda":
            raise ValueError("A triagem precisa terminar antes da oferta")
        livres = tuple(livres)
        if any(h.utcoffset() is None for h in livres):
            raise ValueError("Horários devem incluir fuso")
        self.horarios = tuple(sorted({h.astimezone(FUSO) for h in livres}))
        if not self.horarios:
            return self._responder_modo("Não encontrei horários livres para esses dias.")
        self.etapa = "horario"
        self.dia_atual = 0
        return self.quadros()

    def dados_do_pedido(self):
        r = self.respostas
        exame = {"Sim": "Você vai trazer o exame indicado", "Não": "Você informou que não vai trazer exames",
                 "Não sei": "Você ainda não sabe se vai trazer exames"}[r["exams"]]
        if "exam_kind" in r:
            exame += f": {r['exam_kind']}"
        h = self.escolha
        return (f"O motivo da sua consulta é {r['motive']}. O tipo de consulta que você escolheu é {r['visit']}. {exame}. "
                f"Horário escolhido: {data_falada(h.date())}, {hora_falada(h)}, horário de Brasília.")

    def resumo(self):
        dados = self.dados_do_pedido()
        return self._responder_modo(
            dados + " Para pedir a reserva, diga confirmo. Para mudar os dados, diga corrigir.",
            dados + " Confirme o pedido ou corrija os dados.",
            ("Confirmar", "Corrigir"),
        )

    def receber_audio_triagem(self, evento, audio, *, modelo):
        """O receptor fornece o ID e os bytes, ou uma leitura adiada da mídia."""
        if not isinstance(evento, str) or not evento.strip():
            raise ValueError("Áudio sem identificador de mensagem")
        with self._entrada_lock:
            if self.modo == "Por texto" and self.etapa != "modo":
                return []
            if evento in self._audios_recebidos or self.etapa not in (*ROTULOS, "aguardando_paciente"):
                return []
            self._audios_recebidos.add(evento)
            if self.etapa == "aguardando_paciente":
                return self.receber("Oi")
            vez = self._vez
        try:
            conteudo = audio() if callable(audio) else audio
            fala = transcrever(conteudo, modelo=modelo)
        except AudioIncompreensivel:
            fala = ""
        except EscutaIndisponivel:
            with self._entrada_lock:
                if self._vez != vez:
                    return []
                return par("A escuta está indisponível agora. Você pode tentar por voz mais tarde ou responder por texto.")
        with self._entrada_lock:
            if self._vez != vez:
                return []
            chave = normalizar(fala)
            if chave.startswith("eu "):
                chave = chave[3:]
            if self.resposta_pendente is not None:
                return self.receber(chave) if chave else self.perguntar()
            opcoes = {normalizar(opcao) for opcao in self.opcoes[self.etapa]}
            escolha = FRASES_DA_TRIAGEM[self.etapa].get(chave, chave)
            comandos = {"corrigir", "quero corrigir", "voltar"}
            if self.etapa == "modo":
                comandos.update(("voz", "texto"))
            if normalizar(escolha) not in opcoes and escolha not in comandos:
                pergunta, quadro = self.perguntar()
                return [Mensagem("audio", "Não entendi sua resposta. " + pergunta.texto), quadro]
            return self.receber(escolha)

    def receber(self, entrada):
        with self._entrada_lock:
            saida = self._receber(entrada)
            if saida:
                self._vez += 1
            return saida

    def _receber(self, entrada):
        chave = normalizar(entrada)
        if not chave:
            return []
        if self.etapa == "aguardando_paciente":
            self.etapa = "modo"
            boas_vindas = ("Olá, eu sou a NIA. Vou ajudar com o seu pedido. A consulta só fica marcada "
                           "quando o médico aprovar. Você prefere conversar por voz ou por texto? Pode responder por áudio.")
            return par(boas_vindas, opcoes=self.opcoes["modo"])
        if self.etapa in ("aguardando_medico", "reserva_pendente", "concluido"):
            return []
        if self.resposta_pendente is not None:
            if chave in ("trocar", "troca", "quero trocar", "corrigir", "quero corrigir", "voltar"):
                self.resposta_pendente = None
                return self.perguntar()
            if chave in ("confirmar", "confirmo", "quero confirmar", "pode confirmar", "sim confirmo"):
                return self._aceitar_resposta()
            return self.perguntar()
        if chave in ("corrigir", "quero corrigir", "voltar"):
            if self.escolha is not None:
                self.escolha = None
                self.etapa = "horario"
                return self.quadros()
            if self.respostas:
                self.etapa, _ = self.respostas.popitem()
                self.horarios = ()
            else:
                self.etapa = "modo"
            return self.perguntar()
        if self.etapa == "confirmacao":
            if chave in ("confirmo", "sim confirmo", "sim", "confirmar"):
                self.pedido_medico = uuid4().hex
                self.etapa = "aguardando_medico"
                return self._responder_modo(
                    "Recebi seu pedido. A consulta ainda aguarda a confirmação do médico. Vou avisar você por aqui."
                )
            return self.resumo()
        if self.etapa == "horario":
            dias = sorted({h.date() for h in self.horarios})
            if chave in ("outro dia", "proximo dia"):
                self.dia_atual = (self.dia_atual + 1) % len(dias)
                return self.quadros()
            candidatos = []
            for h in self.horarios:
                nomes = {normalizar(h.strftime("%d/%m/%Y %H:%M"))}
                if self.modo != "Por voz" or h.date() == dias[self.dia_atual]:
                    nomes.update((normalizar(h.strftime("%H:%M")), normalizar(hora_falada(h))))
                if chave in nomes:
                    candidatos.append(h)
            if len(candidatos) != 1:
                return self.quadros()
            self.escolha = candidatos[0]
            self.etapa = "confirmacao"
            return self.resumo()
        if self.etapa == "consulta_agenda":
            return []
        opcoes = self.opcoes[self.etapa]
        nomes = {normalizar(op): op for op in opcoes}
        if self.etapa == "modo":
            nomes.update(voz="Por voz", texto="Por texto")
        escolha = nomes.get(chave)
        if escolha is None:
            return self.perguntar()
        self.resposta_pendente = escolha
        return self.perguntar()

    def _aceitar_resposta(self):
        escolha = self.resposta_pendente
        self.resposta_pendente = None
        if self.etapa == "modo":
            self.modo = escolha
            self.etapa = "motive"
            return self.perguntar()
        etapa = self.etapa
        self.respostas[etapa] = escolha
        if etapa == "exam_kind" or (etapa == "exams" and escolha != "Sim"):
            self.etapa = "consulta_agenda"
            return self._responder_modo(
                "Obrigada pelas informações. Vou verificar os horários disponíveis para a sua consulta. "
                "Depois, você poderá escolher a opção que preferir."
            )
        self.etapa = ETAPAS[ETAPAS.index(etapa) + 1]
        return self.perguntar()

    def _aplicar_decisao_medica(self, pedido, aprovada, *, enfileirar):
        """Chamado pela entrega após vincular a resposta do médico ao pedido atual."""
        with self._entrada_lock:
            if self.etapa != "aguardando_medico" or pedido != self.pedido_medico:
                return []
            if aprovada:
                self.etapa = "reserva_pendente"
                return []
            mensagens = self._responder_modo(
                "O médico não pôde atender nesse horário. Vou procurar outras opções para você."
            )
            enfileirar(mensagens)
            self.pedido_medico = None
            self.escolha = None
            self.horarios = ()
            self.dia_atual = 0
            self.etapa = "consulta_agenda"
            return mensagens

    def reserva_verificada(self, horario, *, enfileirar=None):
        """Chamar somente após verificar a reserva no banco e na Agenda."""
        with self._entrada_lock:
            if self.etapa == "concluido" and self.escolha == horario:
                return []
            if self.etapa != "reserva_pendente" or horario != self.escolha:
                raise ValueError("Reserva divergente ou sem aceite do médico")
            mensagens = par(
                f"Agendamento confirmado para {data_falada(horario.date())}, "
                f"{hora_falada(horario)}, horário de Brasília.",
                f"Consulta confirmada para *{horario:%d/%m/%Y às %H:%M}* (horário de Brasília).",
            )
            if enfileirar is not None:
                enfileirar(mensagens)
            self.etapa = "concluido"
            return mensagens
