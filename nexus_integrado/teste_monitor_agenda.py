"""Testes determinísticos do monitor de agenda — ZERO rede."""
import os
import tempfile
import unittest

from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_engine import ScheduleError
from nexus_monitor_agenda import MonitorAgenda

START='2026-10-20T00:00:00-03:00'
END='2026-11-20T00:00:00-03:00'
NOW='2026-10-20T10:00:00-03:00'
LATER='2026-10-20T10:05:00-03:00'

def event(ident='ev1',start='2026-10-22T14:00:00-03:00',end='2026-10-22T15:00:00-03:00',**kwargs):
    return {'id':ident,'start':{'dateTime':start},'end':{'dateTime':end},'summary':'SIGILO! Nome de paciente',**kwargs}

class FakeGoogle:
    def __init__(self, mapping=None):
        self.events = {'cal_a':[event()]}
        self.mapping=mapping or {'dentista1':'cal_a'}
        self.pages = None
        self.fails = set()
        self.calls=[]
        self.reader = GoogleCalendarSomenteLeitura(self.mapping, token='test-only',fetch_page=self.fetch_page)

    def fetch_page(self,calendar_id,query):
        self.calls.append((calendar_id,query))
        if calendar_id in self.fails:
            raise ScheduleError('Falha simulada: nenhuma mudança aceita')
        if self.pages is not None:
            return self.pages[query.get('pageToken','begin')]
        return {'items':self.events.get(calendar_id,[])}

    def monitor(self,path=':memory:',max_pages=20):
        return MonitorAgenda(self.reader,path,max_pages=max_pages)

class TesteMonitor(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGoogle()
        self.mon = self.fake.monitor()

    def tearDown(self):
        self.mon.close()

    def first(self):
        return self.mon.poll(NOW,START,END)

    def later(self):
        return self.mon.poll(LATER,START,END)

    def test_baseline_sem_alerta(self):
        result=self.first()
        self.assertEqual(result['novas_linhas_de_base'],1)
        self.assertEqual(result['alteracoes_detectadas'],0)

    def test_repeticao_idempotente(self):
        self.first()
        self.assertEqual(self.later()['alteracoes_detectadas'],0)
        self.assertEqual(self.mon.pending_alerts(),[])

    def test_evento_novo_ocupado(self):
        self.first()
        self.fake.events['cal_a'].append(event('ev2'))
        self.assertEqual(self.later()['alertas'][0]['category'],'novo_bloqueio')

    def test_cancelado_explicito(self):
        self.first()
        self.fake.events['cal_a']=[{'id':'ev1','status':'cancelled'}]
        result=self.later()
        self.assertEqual(result['alertas'][0]['category'],'cancelamento_sinalizado')
        self.assertEqual(result['consultas_alteradas'],0)

    def test_evento_ausente_nao_e_cancelamento_confirmado(self):
        self.first()
        self.fake.events['cal_a']=[]
        self.assertEqual(self.later()['alertas'][0]['category'],'evento_saiu_da_janela')

    def test_mudanca_horario(self):
        self.first()
        self.fake.events['cal_a']=[event(start='2026-10-22T16:00:00-03:00',end='2026-10-22T17:00:00-03:00')]
        result=self.later()
        self.assertEqual(result['alertas'][0]['category'],'horario_alterado')

    def test_transparente(self):
        self.first()
        self.fake.events['cal_a']=[event(transparency='transparent')]
        self.assertEqual(self.later()['alertas'][0]['category'],'evento_agora_transparente')

    def test_novo_cancelado_nao_dispara_alerta(self):
        self.first()
        self.fake.events['cal_a'].append({'id':'missing','status':'cancelled'})
        self.assertEqual(self.later()['alteracoes_detectadas'],0)

    def test_novo_transparente_nao_dispara_alerta(self):
        self.first()
        self.fake.events['cal_a'].append(event('ev2',transparency='transparent'))
        self.assertEqual(self.later()['alteracoes_detectadas'],0)

    def test_reaparece_como_ocupado(self):
        self.first()
        self.fake.events['cal_a']=[event(transparency='transparent')]
        self.later()
        self.fake.events['cal_a']=[event()]
        self.assertEqual(self.later()['alertas'][0]['category'],'novo_bloqueio')

    def test_modificacao_duas_vezes_sem_repetir(self):
        self.first()
        self.fake.events['cal_a']=[event(start='2026-10-22T15:00:00-03:00',end='2026-10-22T16:00:00-03:00')]
        self.assertEqual(self.later()['alteracoes_detectadas'],1)
        self.assertEqual(self.later()['alteracoes_detectadas'],0)

    def test_falha_remota_preserva_base(self):
        self.first()
        self.fake.events['cal_a']=[]
        self.fake.fails.add('cal_a')
        with self.assertRaises(ScheduleError): self.later()
        self.assertEqual(self.mon.pending_alerts(),[])
        self.fake.fails.clear()
        self.assertEqual(self.later()['alteracoes_detectadas'],1)

    def test_pagina_sem_items_preserva_base(self):
        self.first()
        self.fake.pages={'begin':{'erro':'protocolo'}}
        with self.assertRaises(ScheduleError): self.later()
        self.assertEqual(self.mon.pending_alerts(),[])

    def test_paginacao_completa(self):
        self.first()
        self.fake.pages={'begin':{'items':[event('ev1')],'nextPageToken':'p2'},
                          'p2':{'items':[event('ev2')]}}
        result=self.later()
        self.assertEqual(result['alteracoes_detectadas'],1)
        self.assertEqual(self.fake.calls[-1][1]['pageToken'],'p2')

    def test_paginacao_circular(self):
        self.first()
        self.fake.pages={'begin':{'items':[],'nextPageToken':'p'},
                          'p':{'items':[],'nextPageToken':'p'}}
        with self.assertRaises(ScheduleError): self.later()

    def test_paginacao_limite(self):
        self.first()
        self.mon.max_pages=1
        self.fake.pages={'begin':{'items':[],'nextPageToken':'p'},'p':{'items':[]}}
        with self.assertRaises(ScheduleError): self.later()

    def test_evento_sem_id(self):
        self.first()
        self.fake.events['cal_a']=[{'start':{'dateTime':NOW},'end':{'dateTime':END}}]
        with self.assertRaises(ScheduleError): self.later()

    def test_evento_sem_fim(self):
        self.first()
        self.fake.events['cal_a']=[{'id':'ev2','start':{'dateTime':NOW}}]
        with self.assertRaises(ScheduleError): self.later()

    def test_intervalo_invertido(self):
        self.first()
        self.fake.events['cal_a']=[event(start='2026-10-22T18:00:00-03:00',end='2026-10-22T12:00:00-03:00')]
        with self.assertRaises(ScheduleError): self.later()

    def test_evento_duplicado_entre_paginas(self):
        self.first()
        self.fake.pages={'begin':{'items':[event('ev1')],'nextPageToken':'p'},'p':{'items':[event('ev1')]}}
        with self.assertRaises(ScheduleError): self.later()

    def test_restricao_janela_fixa(self):
        self.first()
        with self.assertRaisesRegex(ScheduleError,'Janela diferente'):
            self.mon.poll(LATER,START,'2026-12-01T00:00:00-03:00')
        self.assertEqual(self.mon.pending_alerts(),[])

    def test_intervalo_busca_invalido(self):
        with self.assertRaises(ScheduleError):
            self.mon.poll(NOW,END,START)

    def test_notificacao_revisada(self):
        self.first()
        self.fake.events['cal_a']=[]
        alert=self.later()['alertas'][0]
        self.assertTrue(self.mon.set_review_status(alert['alert_id'],'reviewed'))
        self.assertFalse(self.mon.set_review_status(alert['alert_id'],'reviewed'))
        self.assertEqual(self.mon.pending_alerts(),[])

    def test_status_invalido_na_revisao(self):
        with self.assertRaises(ScheduleError): self.mon.set_review_status(1,'accepted')

    def test_persistencia_reabrir(self):
        with tempfile.TemporaryDirectory() as tmp:
            fname=os.path.join(tmp,'monitor.sqlite3')
            a=self.fake.monitor(fname)
            a.poll(NOW,START,END)
            a.close()
            self.fake.events['cal_a']=[]
            b=self.fake.monitor(fname)
            try:
                self.assertEqual(b.poll(LATER,START,END)['alteracoes_detectadas'],1)
                self.assertEqual(b.poll(LATER,START,END)['alteracoes_detectadas'],0)
            finally:
                b.close()

    def test_nao_salva_nome_paciente(self):
        self.first()
        self.fake.events['cal_a']=[event(start='2026-10-22T15:00:00-03:00',end='2026-10-22T16:00:00-03:00')]
        self.later()
        rows=self.mon.db.iterdump()
        contents='\n'.join(rows)
        self.assertNotIn('SIGILO!',contents)
        self.assertNotIn('ev1',contents)

    def test_multiplas_agendas_atomicidade_rede(self):
        self.mon.close()
        self.fake=FakeGoogle({'d1':'cal_a','d2':'cal_b'})
        self.fake.events['cal_b']=[event('evb')]
        self.mon=self.fake.monitor()
        base=self.first()
        self.assertEqual(base['novas_linhas_de_base'],2)
        self.fake.events['cal_a']=[]
        self.fake.fails.add('cal_b')
        with self.assertRaises(ScheduleError): self.later()
        self.assertEqual(self.mon.pending_alerts(),[])
        self.fake.fails.clear()
        self.assertEqual(self.later()['alteracoes_detectadas'],1)

    def test_uma_agenda_compartilhada_varre_uma_vez(self):
        self.mon.close()
        self.fake=FakeGoogle({'d1':'cal_a','d2':'cal_a'})
        self.mon=self.fake.monitor()
        result=self.first()
        self.assertEqual(result['agendas_verificadas'],1)
        self.assertEqual(len(self.fake.calls),1)

    def test_evento_dia_inteiro(self):
        self.first()
        self.fake.events['cal_a'].append({'id':'feriado','start':{'date':'2026-10-23'},'end':{'date':'2026-10-24'}})
        self.assertEqual(self.later()['alertas'][0]['category'],'novo_bloqueio')

    def test_nao_envia_mensagens(self):
        self.first()
        self.fake.events['cal_a']=[]
        r=self.later()
        self.assertEqual(r['mensagens_enviadas'],0)
        self.assertEqual(r['consultas_alteradas'],0)

if __name__ == '__main__':
    unittest.main()
