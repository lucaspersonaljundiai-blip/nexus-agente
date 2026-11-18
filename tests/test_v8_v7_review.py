from datetime import datetime, timedelta, timezone
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from scripts.v6_pg_offer_store import StoredOffer
from scripts.v6_reused_menus import V6Offer
from scripts.v7_conversation import Conversation, from_dict, pending, to_dict, WELCOME
from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_private_flow import V7PrivateFlow
from scripts.v7_questionnaire_wsgi import V7QuestionnaireIngress
from scripts.v8_v7_review import V8V7Review
from scripts.v8_whatsapp_ingress import EntradaWhatsApp


class V8V7ReviewTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2028, 3, 21, 16, tzinfo=timezone.utc)
        self.horario = self.now + timedelta(minutes=15)
        self.chave = b'x' * 32
        self.paciente, self.medico, self.linha = '10000000001', '10000000002', '67890'
        self.run = 'nia-v6-v7-ensaio-v8'
        self.entrada = EntradaWhatsApp(Path(self.enterContext(TemporaryDirectory())) / 'fila.sqlite',
            sessao=self.run, conta='12345', linha=self.linha, paciente=self.paciente, medico=self.medico,
            chave_meta=self.chave, inicio=self.now, fim=self.now + timedelta(minutes=20))
        self.envios = Mock(side_effect=['wamid.pedido-medico', 'wamid.briefing-medico'])
        self.review = V8V7Review(entrada=self.entrada, enviar_texto=self.envios)
        self.offer = StoredOffer(V6Offer(self.run, 'clinica-ficticia', 'b'*64, 'oferta',
            self.now + timedelta(minutes=8), (('slot', self.horario.isoformat()),)),
            'CONFIRMED', 'slot', 'c'*64, 'd'*64)
        self.state = Conversation(stage='ready', medical_review_required=True, answers=(
            ('motive','revisao_ficticia'), ('visit','retorno'), ('exams','nao')))
        self.store = V7PgConversation(Mock(), run_id=self.run, clinic_id='clinica-ficticia',
            sender_digest='b'*64, digest_key=self.chave, current_authority=lambda: True, enabled=True)
        self.store.snapshot = Mock(return_value=self.state)
        self.store.receive = Mock(return_value='ANSWER_COMMITTED')
        self.ingress = V7QuestionnaireIngress(store=self.store, app_secret=self.chave,
            phone_id=self.linha, sender=self.paciente, medical_receiver=self.entrada)

    def signed(self, category, item):
        valor = {'messaging_product':'whatsapp', 'metadata':{'phone_number_id':self.linha},
                 category:[{**item, 'timestamp':str(int(self.now.timestamp()))}]}
        corpo = json.dumps({'object':'whatsapp_business_account', 'entry':[
            {'id':'12345','changes':[{'field':'messages','value':valor}]}]}).encode()
        return corpo, 'sha256=' + hmac.digest(self.chave, corpo, 'sha256').hex()

    def choice(self, nome, *, id='decisao', remetente=None, contexto='wamid.pedido-medico'):
        return self.signed('messages', {'id':'wamid.'+id, 'from':remetente or self.medico,
            'type':'text', 'text':{'body':nome}, 'context':{'id':contexto}})

    def test_same_ingress_dispatches_by_bound_role(self):
        pacote = self.choice('2', remetente=self.paciente)
        self.assertEqual(self.ingress.receive(*pacote), 'ANSWER_COMMITTED')
        self.store.receive.assert_called_once()
        self.store.receive.reset_mock()
        corpo, assinatura = self.choice('Aprovar pedido')
        self.assertEqual(self.ingress.receive(corpo+b' ', assinatura), 'DENIED')
        self.assertEqual(self.ingress.receive(corpo, assinatura), 'MEDICAL_EVENT_COMMITTED')
        self.assertEqual(self.ingress.receive(corpo, assinatura), 'MEDICAL_EVENT_COMMITTED')
        self.store.receive.assert_not_called()
        self.assertIsNone(self.review.decision(self.offer))

    def test_hold_until_exact_signed_acceptance_and_verified_calendar(self):
        phases = {'lookup_text','lookup_audio','slots_audio','summary_audio'}
        menus = {'SLOT':'ACCEPTED','CONFIRM':'ACCEPTED'}
        self.store.auxiliary_state = lambda p: 'ACCEPTED' if p in phases else None
        self.store.send_auxiliary = Mock(side_effect=lambda phase, **_: phases.add(phase) or 'ACCEPTED_BY_META')
        runtime = SimpleNamespace(config=SimpleNamespace(run_id=self.run, recipient=self.paciente, offer_ref='oferta'),
            binding={'clinic_id':'clinica-ficticia'}, sender_digest='b'*64,
            offers=SimpleNamespace(current=lambda _: self.offer), clock=lambda: self.now,
            tick_once=Mock(return_value='BOOKING_TICK'), bind_professional_review=Mock(),
            reviewed_booking_exists=Mock(return_value=False),
            pilot=SimpleNamespace(_menu_sender=Mock(), _ingress=SimpleNamespace(_test_phone_number_id=self.linha)))
        flow = V7PrivateFlow(runtime=runtime, conversation=self.store, wire=Mock(), medical_review=self.review)
        flow._menu_state = menus.get
        check = runtime.bind_professional_review.call_args.kwargs['reviewed']
        self.assertEqual(flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(flow.tick_once(), 'V8_WAITING_MEDICAL_REVIEW')
        self.assertEqual(flow.tick_once(), 'V8_WAITING_MEDICAL_REVIEW')
        self.envios.assert_called_once()
        self.assertIn('13 horas e 15 minutos', self.envios.call_args.args[1])
        self.assertEqual(self.ingress.receive(*self.choice('Aprovar pedido',
            id='errado', contexto='wamid.outro')), 'MEDICAL_EVENT_COMMITTED')
        self.assertFalse(check(self.offer))
        self.assertEqual(flow.tick_once(), 'V8_WAITING_MEDICAL_REVIEW')
        runtime.tick_once.assert_not_called()
        self.assertEqual(self.ingress.receive(*self.choice('Aprovar pedido')), 'MEDICAL_EVENT_COMMITTED')
        self.assertTrue(check(self.offer))
        self.assertEqual(flow.tick_once(), 'BOOKING_TICK')
        self.envios.assert_called_once()
        menus['RECEIPT'] = 'ACCEPTED'
        phases.update(('confirmed_audio','end_text','end_audio'))
        self.assertEqual(flow.tick_once(), 'V8_WAITING_BRIEFING')
        self.now += timedelta(minutes=5)
        self.assertEqual(flow.tick_once(), 'V8_WAITING_BRIEFING')
        self.envios.assert_called_once()
        runtime.reviewed_booking_exists.return_value = True
        self.assertEqual(flow.tick_once(), 'V8_WAITING_BRIEFING')
        self.assertEqual(flow.tick_once(), 'V8_WAITING_BRIEFING')
        self.assertEqual(self.envios.call_count, 2)
        self.assertEqual(self.envios.call_args.args[1].splitlines()[1:], [
            'Motivo da consulta: Revisão', 'Tipo de consulta: Retorno', 'Exames: Não pretende apresentar'])
        self.assertEqual(self.ingress.receive(*self.signed('statuses', {'id':'wamid.briefing-medico',
            'recipient_id':self.medico, 'status':'delivered'})), 'MEDICAL_EVENT_COMMITTED')
        self.assertEqual(flow.tick_once(), 'V7_COMPLETE')

    def test_refusal_prevents_briefing_and_survives_a_restart(self):
        respostas = {'motive':'Revisão','visit':'Retorno','exams':'Não'}
        self.review.request_once(self.offer, respostas, agora=self.now)
        self.ingress.receive(*self.choice('Recusar pedido'))
        self.assertEqual(self.review.decision(self.offer), 'recusar pedido')
        self.ingress.receive(*self.choice('Aprovar pedido', id='mudanca'))
        nova = V8V7Review(entrada=self.entrada, enviar_texto=self.envios)
        self.assertEqual(nova.decision(self.offer), 'recusar pedido')
        with self.assertRaises(PermissionError):
            nova.schedule_verified_briefing(self.offer, respostas)

    def test_v7_persisted_states_keep_the_original_greeting(self):
        antigo = to_dict(Conversation(phase='text'))
        self.assertNotIn('medical_review_required', antigo)
        self.assertEqual(pending(from_dict(antigo)).text, WELCOME)
        v8 = Conversation(phase='text', medical_review_required=True)
        self.assertIn('aprovação do médico', pending(from_dict(to_dict(v8))).text)
