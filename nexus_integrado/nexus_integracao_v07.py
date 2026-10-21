"""NEXUS Dentário v0.7 — ponte monitor -> aprovação -> motor -> fila DEMO.

Apenas testes fictícios. Nenhum envio real, nenhuma gravação no Google Agenda.

A ligação entre um evento externo e uma consulta interna deve ser EXPLÍCITA e
verificada sobre a linha de base. Não é seguro inferir cancelamento a partir
apenas de um evento ausente ou de um horário que se tornou transparente.

Esta ponte aplica mudanças somente no SQLite local mediante aprovação humana.
Outras integrações continuam SOMENTE-LEITURA ou SIMULADAS. Não utilizar em
produção ou com dados de pacientes reais.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_monitor_agenda import MonitorAgenda
from nexus_operacao import NexusOperacao


class NexusIntegracaoV07:
    def __init__(self, motor: NexusMotor, monitor: MonitorAgenda, operacao: NexusOperacao):
        if operacao.motor is not motor:
            raise ScheduleError('Motor e operação devem usar a mesma conexão local')
        self.motor = motor
        self.monitor = monitor
        self.operacao = operacao
        self.db = motor.con
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS nexus_calendar_links (
                calendar_id TEXT NOT NULL,
                event_key TEXT NOT NULL,
                appointment_id INTEGER NOT NULL UNIQUE REFERENCES appointments(id),
                original_slot_id TEXT NOT NULL REFERENCES slots(id),
                original_starts TEXT NOT NULL,
                original_ends TEXT NOT NULL,
                PRIMARY KEY(calendar_id,event_key)
            );
            CREATE TABLE IF NOT EXISTS nexus_alert_actions (
                calendar_id TEXT NOT NULL,
                event_key TEXT NOT NULL,
                alert_id INTEGER NOT NULL,
                appointment_id INTEGER NOT NULL REFERENCES appointments(id),
                slot_id TEXT NOT NULL REFERENCES slots(id),
                processed_at TEXT NOT NULL,
                approved_by TEXT NOT NULL,
                result TEXT NOT NULL,
                PRIMARY KEY(calendar_id,alert_id)
            );
        ''')

    def link_demo_event(self, *, calendar_id: str, event_id: str, appointment_id: int):
        """Vincular evento à consulta ANTES do cancelamento (baseline obrigatória).

        Evento/sistema DEMO explicitamente identificado; o ID do evento é
        descartado, guardamos apenas SHA256(calendar_id + ID).
        """
        if not isinstance(event_id,str) or not event_id.startswith('demo:'):
            raise ScheduleError('Somente eventos de TESTE demo:* são permitidos')
        if not isinstance(calendar_id,str) or not calendar_id.startswith('demo:'):
            raise ScheduleError('Somente agendas de TESTE demo:* são permitidas')
        event_key = self.monitor._key(calendar_id,event_id)
        with self.motor.tx():
            snapshot = self.monitor.db.execute('''SELECT status,starts,ends FROM monitor_events
                WHERE calendar_id=? AND event_key=?''',(calendar_id,event_key)).fetchone()
            if not snapshot or snapshot['status']!='busy':
                raise ScheduleError('Vínculo exige evento ocupado na linha de base')
            a = self.db.execute('''SELECT a.*,s.provider_id,s.start_at,s.end_at
                FROM appointments a JOIN slots s ON s.id=a.slot_id WHERE a.id=?''',(appointment_id,)).fetchone()
            if not a or a['status']!='scheduled':
                raise ScheduleError('Consulta interna ativa não encontrada')
            expected_cal = self.monitor.google.mapping.get(a['provider_id'])
            if expected_cal!=calendar_id:
                raise ScheduleError('Agenda externa não pertence ao profissional da consulta')
            if dt(snapshot['starts'])!=dt(a['start_at']) or dt(snapshot['ends'])!=dt(a['end_at']):
                raise ScheduleError('Horário externo divergente da consulta vinculada')
            self.db.execute('''INSERT INTO nexus_calendar_links
                (calendar_id,event_key,appointment_id,original_slot_id,original_starts,original_ends)
                VALUES (?,?,?,?,?,?)''',
                (calendar_id,event_key,appointment_id,a['slot_id'],a['start_at'],a['end_at']))
        return {'status':'linked_demo','appointment_id':appointment_id}

    def poll_and_review(self, *, now: str, window_start: str, window_end: str) -> dict[str, Any]:
        """Varre fonte de teste; não cancela nem aciona mensagens sozinho."""
        snapshot=self.monitor.poll(now,window_start,window_end)
        return {'monitor':snapshot,'revisao':self.review_queue()}

    def review_queue(self):
        """Fila resumida sem nome, telefone ou detalhes de saúde."""
        items=[]
        for alert in self.monitor.pending_alerts():
            linked=self.db.execute('''SELECT appointment_id FROM nexus_calendar_links
                WHERE calendar_id=? AND event_key=?''',
                (alert['calendar_id'],self._event_key(alert['id']))).fetchone()
            items.append({'alert_id':alert['id'],'category':alert['category'],
                'appointment_id':linked['appointment_id'] if linked else None,
                'status':'aguardando_revisao'})
        return items

    def _alert(self, alert_id: int):
        return self.monitor.db.execute('SELECT * FROM monitor_alerts WHERE id=?',(alert_id,)).fetchone()

    def _event_key(self, alert_id: int) -> str:
        a=self._alert(alert_id)
        if not a:
            raise ScheduleError('Alerta inexistente')
        return a['event_key']

    def approve_cancel_demo(self, alert_id: int, now: str, *, approved_by: str,
                            explicit_confirmation: bool = False) -> dict[str,Any]:
        """Confirma cancelamento externo em SQLite local e prepara oferta DEMO.

        Para segurança, exige assinatura textual do revisor e confirmação explícita.
        Se a fonte estiver indisponível / houver conflito, falha fechada.
        Proposta e cancelamento são persistidos na mesma transação SQLite.
        A atualização do status no MONITOR (banco separado) é retomável:
        reprocessar o mesmo alerta devolve resultado sem duplicar consultas.
        """
        dt(now)
        if not explicit_confirmation or not isinstance(approved_by,str) or not approved_by.strip():
            raise ScheduleError('Aprovação humana explícita obrigatória')
        if approved_by.strip().lower() in ('nexus','bot','auto','automatico','automático'):
            raise ScheduleError('Aprovação não pode ser atribuída ao próprio agente')
        alert=self._alert(alert_id)
        if not alert or alert['category']!='cancelamento_sinalizado':
            raise ScheduleError('Apenas cancelamentos explícitos são elegíveis')
        identity=(alert['calendar_id'],alert['event_key'])
        # Permite retry após erro ao atualizar status no banco separado do monitor.
        processed=self.db.execute('''SELECT * FROM nexus_alert_actions
            WHERE calendar_id=? AND alert_id=?''',(alert['calendar_id'],alert_id)).fetchone()
        if processed:
            self._mark_reviewed(alert_id)
            return {'status':'already_processed','slot_id':processed['slot_id'],
                    'appointment_id':processed['appointment_id'],'outcome':processed['result']}
        if alert['review_status']!='pending':
            raise ScheduleError('Alerta já revisado ou descartado')
        link=self.db.execute('''SELECT * FROM nexus_calendar_links
            WHERE calendar_id=? AND event_key=?''',identity).fetchone()
        if not link:
            raise ScheduleError('Evento não está vinculado a consulta interna validada')
        if not alert['old_starts'] or not alert['old_ends'] or (
            dt(alert['old_starts'])!=dt(link['original_starts']) or
            dt(alert['old_ends'])!=dt(link['original_ends'])):
            raise ScheduleError('Alerta não corresponde à janela inicialmente agendada')
        state=self.monitor.db.execute('''SELECT status FROM monitor_events
            WHERE calendar_id=? AND event_key=?''',identity).fetchone()
        if not state or state['status']!='cancelled':
            raise ScheduleError('O cancelamento não está confirmado no último snapshot')
        booked=self.db.execute('''SELECT a.id,a.status,a.slot_id,s.start_at
            FROM appointments a JOIN slots s ON s.id=a.slot_id WHERE a.id=?''',
            (link['appointment_id'],)).fetchone()
        if not booked or booked['status']!='scheduled' or booked['slot_id']!=link['original_slot_id']:
            raise ScheduleError('A consulta interna mudou; revisão manual necessária')
        if dt(booked['start_at'])<=dt(now):
            raise ScheduleError('Consulta vencida: não oferecer horário passado')
        slot=self.motor._slot(link['original_slot_id'])
        # Verifica ONLINE (ou mock) que nenhum outro evento ocupa a vaga. O
        # monitor sozinho não garante que ela esteja livre neste instante.
        if not self.operacao.slot_guard(slot):
            raise ScheduleError('A agenda externa indica ocupação do horário')
        with self.motor.tx():
            # Revalida dentro da transação; as regras locais não dependem apenas
            # do momento anterior à transação.
            if not self.operacao.slot_guard(slot):
                raise ScheduleError('Conflito externo durante a aprovação')
            vacancy=self.motor.cancel(link['appointment_id'])
            outcome=self.operacao.queue_for_vacancy(vacancy,now)
            self.db.execute('''INSERT INTO nexus_alert_actions
                (calendar_id,event_key,alert_id,appointment_id,slot_id,processed_at,approved_by,result)
                VALUES (?,?,?,?,?,?,?,?)''',
                (*identity,alert_id,link['appointment_id'],vacancy,now,approved_by.strip(),outcome['status']))
            self.operacao._audit(now,'external_cancel_approved',
                slot_id=vacancy,alert_id=alert_id,approval='manual_demo',result=outcome['status'])
        self._mark_reviewed(alert_id)
        return {'status':'approved_demo','slot_id':vacancy,
                'appointment_id':link['appointment_id'], 'queue':outcome,
                'real_messages_sent':0,'external_events_written':0}

    def _mark_reviewed(self, alert_id):
        # Se gravação separada falhar, transação anterior é recuperável e
        # idempotente. Próxima chamada tentará atualizar o status novamente.
        a=self._alert(alert_id)
        if a['review_status']=='pending':
            if not self.monitor.set_review_status(alert_id,'reviewed'):
                raise ScheduleError('Falha ao marcar revisão; execute novamente')
        elif a['review_status']!='reviewed':
            raise ScheduleError('Estado de revisão conflitante')

    def reject_alert(self, alert_id: int):
        alert=self._alert(alert_id)
        if not alert or alert['review_status']!='pending':
            raise ScheduleError('Alerta não está pendente')
        return self.monitor.set_review_status(alert_id,'dismissed')
