"""Private V8 review attached to an existing V7 offer and questionnaire."""
from datetime import datetime, timedelta
import hashlib
import json

from .v6_private_confirmed_executor import confirmed_request
from .v8_atendimento import FUSO, data_falada, hora_falada, normalizar
from .v8_entrega import Entrega
from .v8_whatsapp_ingress import EntradaWhatsApp


class V8V7Review:
    def __init__(self, *, entrada, enviar_texto):
        if type(entrada) is not EntradaWhatsApp or not callable(enviar_texto):
            raise ValueError('V8 review requires a bound test receiver and transport')
        self.entrada = entrada
        self.enviar_texto = enviar_texto
        self.paciente = next(n for n, papel in entrada.papeis.items() if papel == 'paciente')
        self.medico = next(n for n, papel in entrada.papeis.items() if papel == 'medico')
        self.entrega = Entrega(entrada.caminho, sessao=entrada.sessao,
                               linha=entrada.linha, destinatario=self.paciente)

    def _pedido(self, offer):
        request = confirmed_request(offer)
        if request is None or request.run_id != self.entrada.sessao:
            raise PermissionError('V8 review requires the patient confirmation of this run')
        ref = request.operation_ref + ':' + offer.confirmation_event_digest
        horario = datetime.fromisoformat(dict(offer.offer.options)[request.slot_id])
        if horario.utcoffset() is None:
            raise ValueError('The selected slot must preserve its time zone')
        return hashlib.sha256(ref.encode('ascii')).hexdigest(), horario.astimezone(FUSO)

    def request_once(self, offer, respostas, *, agora):
        pedido, horario = self._pedido(offer)
        resumo = (f'{respostas["motive"]} · {respostas["visit"]}. '
                  f'Horário escolhido: {data_falada(horario.date())}, {hora_falada(horario)}.')
        revisao = self.entrega._solicitar_revisao(pedido, horario, resumo, self.medico)
        revisao.despachar_proximo(enviar_audio=None, enviar_texto=self.enviar_texto, agora=agora)

    def decision(self, offer):
        pedido, horario = self._pedido(offer)
        with self.entrega.conexao() as db, db:
            db.execute('BEGIN IMMEDIATE')
            registro = db.execute(
                'SELECT e.provedor, r.decisao FROM v8_revisoes_medicas r JOIN v8_envios e '
                'ON e.sessao=r.medico_sessao AND e.evento=r.pedido AND e.indice=0 '
                'WHERE r.pedido=? AND r.paciente_sessao=? AND r.medico=? AND r.horario=?',
                (pedido, self.entrada.sessao, self.medico, horario.isoformat()),
            ).fetchone()
            if registro is None or registro[0] is None:
                return None
            provedor, decisao = registro
            if decisao is not None:
                return decisao
            respostas = db.execute(
                "SELECT evento, dados FROM v8_entrada_whatsapp WHERE sessao=? "
                "AND classe='mensagem' AND papel='medico' AND json_extract(dados, '$.contexto')=? "
                'ORDER BY ordem', (self.entrada.sessao, provedor),
            ).fetchall()
            opcoes = {normalizar(json.loads(dados)['texto']) for _, dados in respostas}
            if len(opcoes) != 1:
                return None
            decisao = opcoes.pop()
            if decisao not in ('aprovar pedido', 'recusar pedido'):
                return None
            db.execute('UPDATE v8_revisoes_medicas SET decisao=?, evento=? WHERE pedido=?',
                       (decisao, respostas[0][0], pedido))
            return decisao

    def schedule_verified_briefing(self, offer, respostas):
        """The private flow calls this after the V7 verified-booking receipt."""
        if self.decision(offer) != 'aprovar pedido':
            raise PermissionError('V8 briefing requires the exact approved request')
        pedido, horario = self._pedido(offer)
        with self.entrega.conexao() as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.entrega._guardar_briefing(db, pedido, horario, respostas, self.medico)

    def dispatch_briefing(self, offer, *, relogio, reserva_vigente):
        pedido, horario = self._pedido(offer)
        agora = relogio()
        if agora < horario - timedelta(minutes=10):
            return 'V8_WAITING_BRIEFING'
        if agora >= horario:
            return 'V8_BRIEFING_WINDOW_ENDED'
        self.entrega.despachar_briefings(relogio=relogio, enviar_texto=self.enviar_texto,
            reserva_vigente=lambda p, h: (p, h) == (pedido, horario) and reserva_vigente() is True)
        with self.entrega.conexao() as db:
            estados = {row[0] for row in db.execute(
                "SELECT w.classe FROM v8_entrada_whatsapp w JOIN v8_envios e ON w.evento=e.provedor "
                "WHERE w.sessao=? AND w.papel='medico' AND e.sessao=? AND e.evento=?",
                (self.entrada.sessao, f'briefing-{pedido}', pedido))}
        if 'failed' in estados:
            return 'V8_BRIEFING_FAILED'
        if estados.intersection(('delivered', 'read')):
            return 'V8_BRIEFING_DELIVERED'
        return 'V8_WAITING_BRIEFING'
