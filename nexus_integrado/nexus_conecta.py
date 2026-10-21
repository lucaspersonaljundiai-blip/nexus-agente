"""NEXUS Conecta: menu unico com TODAS as vagas compatíveis de antecipação.

Protótipo local, SEM WhatsApp real ou dados pessoais. As escolhas NÃO reservam
horários; cada aceite é revalidado e aplicado atomicamente no SQLite.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from nexus_engine import NexusMotor, ScheduleError, dt


class NexusConecta:
    def __init__(self, motor: NexusMotor, slot_guard=None):
        self.slot_guard = slot_guard or (lambda slot: True)
        self.motor = motor
        self.con = motor.con
        self.con.executescript("""
            CREATE TABLE IF NOT EXISTS choice_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                appointment_id INTEGER NOT NULL REFERENCES appointments(id),
                patient_id TEXT NOT NULL REFERENCES patients(id),
                status TEXT NOT NULL CHECK(status IN ('pending','accepted','declined','expired','unavailable')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                accepted_slot TEXT REFERENCES slots(id),
                windows_json TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_pending_menu_per_patient
                ON choice_proposals(patient_id) WHERE status='pending';
            CREATE TABLE IF NOT EXISTS choice_options (
                proposal_id INTEGER NOT NULL REFERENCES choice_proposals(id),
                option_number INTEGER NOT NULL,
                slot_id TEXT NOT NULL REFERENCES slots(id),
                active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
                PRIMARY KEY(proposal_id, option_number),
                UNIQUE(proposal_id, slot_id)
            );
            CREATE TABLE IF NOT EXISTS incoming_replies (
                event_id TEXT PRIMARY KEY,
                patient_id TEXT NOT NULL,
                proposal_id INTEGER NOT NULL REFERENCES choice_proposals(id),
                result_json TEXT NOT NULL
            );
        """)

    def _source(self, appointment_id: int):
        appt = self.con.execute("""
            SELECT a.*, s.start_at AS old_start, p.accepts_early
            FROM appointments a
            JOIN slots s ON s.id=a.slot_id
            JOIN patients p ON p.id=a.patient_id
            WHERE a.id=?
        """, (appointment_id,)).fetchone()
        if not appt or appt['status'] != 'scheduled':
            raise ScheduleError('Agendamento de origem inexistente ou nao esta ativo')
        if not appt['accepts_early']:
            raise ScheduleError('Paciente nao autorizou propostas de antecipacao')
        return appt

    def _available(self, appt, now: str, windows=None):
        """Todos os slots cadastrados, livres, anteriores ao original e compativeis.

        windows é opcional: se a clínica conhece a disponibilidade do paciente,
        somente horários cobertos integralmente por ela entram no menu.
        """
        now_dt = dt(now)
        results = []
        for slot in self.con.execute('SELECT * FROM slots ORDER BY start_at,provider_id,id').fetchall():
            if (dt(slot['start_at']) <= now_dt or
                    dt(slot['start_at']) >= dt(appt['old_start']) or
                    not self.motor._slot_free(slot['id']) or
                    not self.motor._can_do(slot, appt['procedure']) or
                    not self.motor._patient_free(appt['patient_id'], slot, appt['id']) or
                    not self.slot_guard(slot)):
                continue
            if windows is not None and not self.motor._has_window(windows, slot):
                continue
            results.append(slot)
        return results

    def _expire(self, now: str):
        self.con.execute("UPDATE choice_proposals SET status='expired' WHERE status='pending' AND expires_at<=?", (now,))

    def _options(self, proposal_id: int):
        return self.con.execute("""
            SELECT o.option_number,o.slot_id,o.active,s.start_at,s.end_at,s.provider_id
            FROM choice_options o JOIN slots s ON s.id=o.slot_id
            WHERE o.proposal_id=? ORDER BY o.option_number
        """, (proposal_id,)).fetchall()

    @staticmethod
    def _format_options(options):
        lines = []
        for opt in options:
            stamp = dt(opt['start_at'])
            dias=('seg','ter','qua','qui','sex','sáb','dom')
            lines.append(f"{opt['option_number']}. {stamp.strftime('%d/%m')} ({dias[stamp.weekday()]}) às {stamp.strftime('%H:%M')} — profissional {opt['provider_id']}")
        return lines

    def _snapshot(self, proposal_id: int):
        proposal = self.con.execute('SELECT * FROM choice_proposals WHERE id=?', (proposal_id,)).fetchone()
        opts = [dict(x) for x in self._options(proposal_id) if x['active']]
        if not proposal:
            raise ScheduleError('Proposta inexistente')
        message = (
            'Olá! Temos estas opções para antecipar sua consulta:\n'
            + '\n'.join(self._format_options(opts))
            + '\nResponda com o número da sua escolha ou NÃO para manter sua consulta atual.'
            + '\nOs horários são confirmados somente após nova conferência da agenda.'
        ) if opts else 'No momento, não há horários compatíveis disponíveis para antecipação.'
        return {'proposal_id': proposal_id, 'status':proposal['status'],
                'patient_id':proposal['patient_id'], 'options':opts,
                'message':message, 'expires_at':proposal['expires_at']}

    def _refresh_options(self, proposal_id: int, now: str):
        proposal = self.con.execute('SELECT * FROM choice_proposals WHERE id=?', (proposal_id,)).fetchone()
        if not proposal or proposal['status'] != 'pending':
            raise ScheduleError('Proposta nao esta ativa')
        appt = self._source(proposal['appointment_id'])
        available = self._available(appt, now, json.loads(proposal['windows_json']) if proposal['windows_json'] is not None else None)
        ids = {x['id'] for x in available}
        existing = self._options(proposal_id)
        self.con.executemany('UPDATE choice_options SET active=0 WHERE proposal_id=? AND option_number=?',
                             [(proposal_id,x['option_number']) for x in existing if x['slot_id'] not in ids])
        known = {x['slot_id'] for x in existing}
        self.con.executemany('UPDATE choice_options SET active=1 WHERE proposal_id=? AND option_number=?',
                             [(proposal_id,x['option_number']) for x in existing if x['slot_id'] in ids])
        number = max((x['option_number'] for x in existing), default=0)
        for slot in available:
            if slot['id'] not in known:
                number += 1
                self.con.execute('INSERT INTO choice_options(proposal_id,option_number,slot_id) VALUES (?,?,?)',
                                 (proposal_id,number,slot['id']))
        if not available:
            self.con.execute("UPDATE choice_proposals SET status='unavailable' WHERE id=?",(proposal_id,))

    def create_early_menu(self, appointment_id: int, now: str, ttl_minutes: int=60, windows=None):
        if ttl_minutes <= 0:
            raise ScheduleError('Prazo da proposta deve ser positivo')
        dt(now)
        if windows is not None and any(dt(a) >= dt(b) for a,b in windows):
            raise ScheduleError('Disponibilidade informada invalida')
        with self.motor.tx():
            self._expire(now)
            appt = self._source(appointment_id)
            active = self.con.execute("SELECT * FROM choice_proposals WHERE patient_id=? AND status='pending'",
                                      (appt['patient_id'],)).fetchone()
            if active:
                if active['appointment_id'] != appointment_id:
                    raise ScheduleError('Paciente ja tem uma proposta ativa para outra consulta')
                return self._snapshot(active['id'])  # reusar, nao enviar segunda proposta
            # Nao insistir depois de uma recusa para a mesma consulta.
            refused=self.con.execute("""SELECT 1 FROM choice_proposals
                WHERE appointment_id=? AND status='declined' LIMIT 1""", (appointment_id,)).fetchone()
            if refused:
                return None
            # Uma tentativa vencida so pode ser refeita apos intervalo de 24h.
            expired=self.con.execute("""SELECT expires_at FROM choice_proposals
                WHERE appointment_id=? AND status='expired' ORDER BY id DESC LIMIT 1""",
                (appointment_id,)).fetchone()
            if expired and dt(now)-dt(expired['expires_at']) < timedelta(hours=24):
                return None
            choices = self._available(appt, now, windows)
            if not choices:
                return None
            expires_at=(dt(now)+timedelta(minutes=ttl_minutes)).isoformat()
            proposal_id = self.con.execute("""
                INSERT INTO choice_proposals(appointment_id,patient_id,status,created_at,expires_at,windows_json)
                VALUES (?,?,'pending',?,?,?)
            """,(appointment_id,appt['patient_id'],now,expires_at,
                    json.dumps(windows) if windows is not None else None)).lastrowid
            self.con.executemany('INSERT INTO choice_options(proposal_id,option_number,slot_id) VALUES (?,?,?)',
                                 [(proposal_id,i,slot['id']) for i,slot in enumerate(choices,1)])
            return self._snapshot(proposal_id)

    def _reply(self, proposal_id: int, patient_id: str, answer: str, now: str) -> dict[str, Any]:
        proposal = self.con.execute('SELECT * FROM choice_proposals WHERE id=?', (proposal_id,)).fetchone()
        if not proposal or proposal['patient_id'] != patient_id:
            raise ScheduleError('Proposta nao pertence ao paciente')
        if proposal['status']!='pending':
            return {'status':proposal['status'], 'message':'Proposta já encerrada; nenhuma alteração realizada.'}
        if dt(now)>=dt(proposal['expires_at']):
            self.con.execute("UPDATE choice_proposals SET status='expired' WHERE id=?",(proposal_id,))
            return {'status':'expired','message':'Proposta vencida. Sua consulta original foi mantida.'}
        choice = answer.strip().lower()
        if choice in ('não','nao','n','recusar','manter','cancelar'):
            self.con.execute("UPDATE choice_proposals SET status='declined' WHERE id=?",(proposal_id,))
            return {'status':'declined','message':'Tudo bem! Sua consulta original foi mantida.'}
        match = re.fullmatch(r'(?:opção|opcao|op[.]?)?\s*(\d+)',choice)
        if not match:
            return {'status':'invalid','message':'Responda com o número de uma opção ou NÃO.'}
        option_num = int(match.group(1))
        option = self.con.execute('SELECT * FROM choice_options WHERE proposal_id=? AND option_number=?',
                                  (proposal_id,option_num)).fetchone()
        if not option or not option['active']:
            return {'status':'invalid','message':'Esta opção não está ativa. Consulte as opções atuais.'}
        appt = self._source(proposal['appointment_id'])
        slot = self.motor._slot(option['slot_id'])
        can_move = (dt(slot['start_at'])>dt(now)
                    and dt(slot['start_at']) < dt(appt['old_start'])
                    and self.motor._slot_free(slot['id'])
                    and self.motor._can_do(slot, appt['procedure'])
                    and self.motor._patient_free(patient_id, slot, appt['id'])
                    and self.slot_guard(slot))
        if not can_move:
            self._refresh_options(proposal_id,now)
            updated=self._snapshot(proposal_id)
            return {'status':'unavailable_choice', 'message':
                    'O horário escolhido acabou de ficar indisponível. ' + updated['message'],
                    'options':updated['options']}
        self.con.execute("UPDATE appointments SET status='moved' WHERE id=?",(appt['id'],))
        new_id=self.con.execute("""
            INSERT INTO appointments(patient_id,slot_id,procedure,status,source,origin_id)
            VALUES (?,?,?,'scheduled','early',?)
        """,(patient_id,slot['id'],appt['procedure'],appt['id'])).lastrowid
        self.con.execute("UPDATE choice_proposals SET status='accepted',accepted_slot=? WHERE id=?",
                         (slot['id'],proposal_id))
        return {'status':'accepted','appointment_id':new_id,'new_slot_id':slot['id'],
                'freed_slot_id':appt['slot_id'],
                'message':'Antecipação confirmada. Sua vaga anterior foi liberada.'}

    def process_message(self, *, event_id: str, proposal_id: int, patient_id: str, text: str, now: str):
        """Fachada simulada de webhook. Nunca envia mensagens de verdade.

        O event_id deve ser o ID confiável e único fornecido pelo canal de mensagens.
        """
        dt(now)
        if not event_id or not patient_id:
            raise ScheduleError('Evento e paciente devem ser identificados')
        with self.motor.tx():
            previous=self.con.execute('SELECT * FROM incoming_replies WHERE event_id=?',(event_id,)).fetchone()
            if previous:
                if previous['patient_id']!=patient_id or previous['proposal_id']!=proposal_id:
                    raise ScheduleError('Identificador de evento reutilizado com outra identidade')
                return json.loads(previous['result_json'])
            result=self._reply(proposal_id,patient_id,text,now)
            self.con.execute('INSERT INTO incoming_replies VALUES (?,?,?,?)',
                             (event_id,patient_id,proposal_id,json.dumps(result,ensure_ascii=False)))
            return result

    def current_menu(self, proposal_id: int, now: str):
        """Atualiza o menu para a equipe antes de enviar nova mensagem."""
        with self.motor.tx():
            self._expire(now)
            row=self.con.execute('SELECT * FROM choice_proposals WHERE id=?',(proposal_id,)).fetchone()
            if row and row['status']=='pending':
                self._refresh_options(proposal_id,now)
            return self._snapshot(proposal_id)
