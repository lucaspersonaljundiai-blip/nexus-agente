"""NEXUS Operacao v0.3 — fila local de mensagens e cascata (100% SIMULADO).

NENHUMA mensagem e enviada para WhatsApp, Telegram ou email.
Nao usar dados reais. Identificadores de canal devem ser ficticios (demo:*).
"""
from __future__ import annotations

import json
import hashlib
from datetime import timedelta
from typing import Any
from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_conecta import NexusConecta


class NexusOperacao:
    def __init__(self, motor: NexusMotor, slot_guard=None):
        self.motor = motor
        self.slot_guard = slot_guard or (lambda slot: True)
        self.menu = NexusConecta(motor, slot_guard=self.slot_guard)
        self.db = motor.con
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS contact_routes (
                patient_id TEXT PRIMARY KEY REFERENCES patients(id),
                channel_ref TEXT UNIQUE NOT NULL,
                authorized INTEGER NOT NULL CHECK(authorized IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS nexus_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK(kind IN ('early','waitlist')),
                patient_id TEXT NOT NULL REFERENCES patients(id),
                ref_id INTEGER NOT NULL,
                trigger_slot_id TEXT NOT NULL REFERENCES slots(id),
                dedupe_key TEXT NOT NULL UNIQUE,
                message TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued','simulated','suppressed')),
                created_at TEXT NOT NULL,
                dispatched_at TEXT
            );
            CREATE TABLE IF NOT EXISTS nexus_inbox (
                event_id TEXT PRIMARY KEY,
                channel_ref TEXT NOT NULL,
                result_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS nexus_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL, action TEXT NOT NULL,
                patient_id TEXT, metadata TEXT NOT NULL
            );
        """)
        # Migracao compativel com os bancos SQLite criados pela v0.3.
        columns={r['name'] for r in self.db.execute('PRAGMA table_info(nexus_inbox)')}
        if 'payload_hash' not in columns:
            self.db.execute('ALTER TABLE nexus_inbox ADD COLUMN payload_hash TEXT')

    def _audit(self, now: str, action: str, patient_id: str | None = None, **meta):
        self.db.execute(
            'INSERT INTO nexus_audit(created_at,action,patient_id,metadata) VALUES (?,?,?,?)',
            (now,action,patient_id,json.dumps(meta,ensure_ascii=False,sort_keys=True)))

    def authorize_demo_contact(self, patient_id: str, demo_channel_ref: str, authorized: bool, now: str):
        """Permissao de comunicacao administrada pela clinica; nenhuma inferencia automatica.

        Aceita APENAS identidades falsas demo:... para impedir uso real acidental.
        """
        dt(now)
        if not demo_channel_ref.startswith('demo:') or len(demo_channel_ref) < 6:
            raise ScheduleError('Este prototipo permite somente identidades ficticias demo:*')
        if not self.db.execute('SELECT 1 FROM patients WHERE id=?',(patient_id,)).fetchone():
            raise ScheduleError('Paciente nao cadastrado')
        with self.motor.tx():
            self.db.execute('''INSERT INTO contact_routes(patient_id,channel_ref,authorized)
                VALUES (?,?,?) ON CONFLICT(patient_id) DO UPDATE SET
                channel_ref=excluded.channel_ref, authorized=excluded.authorized''',
                (patient_id,demo_channel_ref,int(authorized)))
            if not authorized:
                # Nao enviar convites que ainda nao foram simulados.
                self.db.execute("UPDATE nexus_outbox SET status='suppressed' WHERE patient_id=? AND status='queued'",(patient_id,))
                self.db.execute("UPDATE choice_proposals SET status='declined' WHERE patient_id=? AND status='pending'",(patient_id,))
                self.db.execute("UPDATE offers SET status='declined' WHERE patient_id=? AND status='pending'",(patient_id,))
            self._audit(now,'contact_permission',patient_id,authorized=bool(authorized))

    def _has_permission(self, patient_id: str) -> bool:
        r=self.db.execute('SELECT authorized FROM contact_routes WHERE patient_id=?',(patient_id,)).fetchone()
        return bool(r and r['authorized'])

    def _has_active_contact(self, patient_id: str) -> bool:
        return bool(self.db.execute(
            "SELECT 1 FROM choice_proposals WHERE patient_id=? AND status='pending'", (patient_id,)
        ).fetchone() or self.db.execute(
            "SELECT 1 FROM offers WHERE patient_id=? AND status='pending'",(patient_id,)
        ).fetchone())

    def _store(self, kind: str, patient_id: str, ref_id: int, trigger: str,
               message: str, now: str):
        key=f'{kind}:{ref_id}'
        with self.motor.tx():
            self.db.execute('''INSERT OR IGNORE INTO nexus_outbox
                (kind,patient_id,ref_id,trigger_slot_id,dedupe_key,message,status,created_at)
                VALUES (?,?,?,?,?,?,'queued',?)''',
                (kind,patient_id,ref_id,trigger,key,message,now))
            row=self.db.execute('SELECT * FROM nexus_outbox WHERE dedupe_key=?',(key,)).fetchone()
            self._audit(now,'outbox_enqueued',patient_id,kind=kind,outbox_id=row['id'],trigger_slot=trigger)
            return dict(row)

    def queue_early(self, appointment_id: int, now: str, *, trigger_slot_id: str,
                    windows=None, ttl_minutes: int=90):
        """Uma unica mensagem contendo TODAS as vagas de antecipacao compativeis."""
        dt(now)
        appt=self.db.execute('SELECT patient_id,slot_id FROM appointments WHERE id=?',(appointment_id,)).fetchone()
        if not appt or not self._has_permission(appt['patient_id']):
            return None
        p=self.menu.create_early_menu(appointment_id,now,ttl_minutes=ttl_minutes,windows=windows)
        if not p or trigger_slot_id not in [o['slot_id'] for o in p['options']]:
            return None
        return self._store('early',appt['patient_id'],p['proposal_id'],trigger_slot_id,p['message'],now)

    def _queue_waitlist(self, slot_id: str, now: str, ttl_minutes: int=90):
        now_dt=dt(now)
        with self.motor.tx():
            slot=self.motor._slot(slot_id)
            if dt(slot['start_at'])<=now_dt or not self.motor._slot_free(slot_id):
                return None
            # Nao disputar por vaga que ja esta prometida numa oferta pendente.
            self.db.execute("UPDATE offers SET status='expired' WHERE slot_id=? AND status='pending' AND expires_at<=?",(slot_id,now))
            if self.db.execute("SELECT 1 FROM offers WHERE slot_id=? AND status='pending'",(slot_id,)).fetchone():
                return None
            attempted={r['patient_id'] for r in self.db.execute('SELECT patient_id FROM offers WHERE slot_id=?',(slot_id,))}
            for w in self.db.execute("SELECT * FROM waitlist WHERE status='active' ORDER BY created_at,id").fetchall():
                pid=w['patient_id']
                if (pid in attempted or not self._has_permission(pid) or self._has_active_contact(pid)
                        or not self.motor._can_do(slot,w['procedure'])
                        or not self.motor._has_window(json.loads(w['windows']),slot)
                        or not self.motor._patient_free(pid,slot) or not self.slot_guard(slot)):
                    continue
                expires_at=(now_dt+timedelta(minutes=ttl_minutes)).isoformat()
                offer_id=self.db.execute('''INSERT INTO offers
                    (slot_id,patient_id,procedure,kind,original_appointment_id,waitlist_id,
                    status,created_at,expires_at)
                    VALUES (?,?,?,'waitlist',NULL,?,'pending',?,?)''',
                    (slot_id,pid,w['procedure'],w['id'],now,expires_at)).lastrowid
                message=(f'Olá! Temos um horário disponível em {dt(slot["start_at"]).strftime("%d/%m às %H:%M")}. '
                         'Você gostaria de confirmar? Responda SIM ou NÃO. '
                         'A vaga só estará confirmada após verificarmos sua resposta.')
                # Salva a fila NA MESMA transacao do convite; nao presume envio.
                self.db.execute('''INSERT INTO nexus_outbox
                    (kind,patient_id,ref_id,trigger_slot_id,dedupe_key,message,status,created_at)
                    VALUES ('waitlist',?,?,?,?,?,'queued',?)''',
                    (pid,offer_id,slot_id,f'waitlist:{offer_id}',message,now))
                row=self.db.execute("SELECT * FROM nexus_outbox WHERE dedupe_key=?",(f'waitlist:{offer_id}',)).fetchone()
                self._audit(now,'waitlist_queued',pid,slot_id=slot_id,offer_id=offer_id)
                return dict(row)
            return None

    def queue_for_vacancy(self, slot_id: str, now: str):
        """Uma oportunidade primeiro para antecipacao; depois lista de espera.

        Um convite por vez para cada vaga, e um UNICO menu por paciente.
        """
        now_dt=dt(now)
        slot=self.motor._slot(slot_id)
        if dt(slot['start_at'])<=now_dt or not self.motor._slot_free(slot_id) or not self.slot_guard(slot):
            return {'status':'not_free'}
        # Se ja ha mensagem ativa motivada por essa vaga, aguarda a resposta.
        current=self.db.execute('''SELECT o.* FROM nexus_outbox o
            WHERE trigger_slot_id=? AND status IN ('queued','simulated') ORDER BY id DESC''',(slot_id,)).fetchall()
        for o in current:
            if o['kind']=='early':
                p=self.db.execute('SELECT status FROM choice_proposals WHERE id=?',(o['ref_id'],)).fetchone()
            else:
                p=self.db.execute('SELECT status FROM offers WHERE id=?',(o['ref_id'],)).fetchone()
            if p and p['status']=='pending':
                return {'status':'already_offered','outbox_id':o['id']}
        matches=self.db.execute('''SELECT a.*,s.start_at AS booked_start
            FROM appointments a JOIN slots s ON s.id=a.slot_id
            JOIN patients p ON p.id=a.patient_id
            WHERE a.status='scheduled' AND p.accepts_early=1 ORDER BY s.start_at,a.id''').fetchall()
        for a in matches:
            if (a['slot_id']==slot_id or dt(a['booked_start'])<=dt(slot['start_at'])
                or not self._has_permission(a['patient_id']) or self._has_active_contact(a['patient_id'])
                or not self.motor._can_do(slot,a['procedure'])
                or not self.motor._patient_free(a['patient_id'],slot,a['id'])):
                continue
            invitation=self.queue_early(a['id'],now,trigger_slot_id=slot_id)
            if invitation:
                return {'status':'early_queued','outbox_id':invitation['id'],'patient_id':a['patient_id']}
        wait=self._queue_waitlist(slot_id,now)
        if wait:
            return {'status':'waitlist_queued','outbox_id':wait['id'],'patient_id':wait['patient_id']}
        return {'status':'no_candidate'}

    def dispatch_demo(self, now: str, max_messages: int=100):
        """Mostra mensagens ficticias, sem contato externo.

        Durante 20:00-07:59, retem a fila. Nao registra envio real.
        """
        local=dt(now)
        if not (8<=local.hour<20):
            return {'status':'quiet_hours','simulated_messages':[]}
        results=[]
        for item in self.db.execute("SELECT * FROM nexus_outbox WHERE status='queued' ORDER BY id LIMIT ?",(max_messages,)).fetchall():
            # Preparar snapshot antes da mudanca de status.
            if not self._has_permission(item['patient_id']):
                with self.motor.tx():
                    self.db.execute("UPDATE nexus_outbox SET status='suppressed' WHERE id=?",(item['id'],))
                continue
            if item['kind']=='early':
                try:
                    menu=self.menu.current_menu(item['ref_id'],now)
                except ScheduleError:
                    menu=None
                valid=bool(menu and menu['status']=='pending' and menu['options'])
                message=menu['message'] if valid else ''
            else:
                offer=self.db.execute('SELECT * FROM offers WHERE id=?',(item['ref_id'],)).fetchone()
                slot=self.motor._slot(offer['slot_id']) if offer else None
                valid=bool(offer and offer['status']=='pending'
                    and dt(offer['expires_at'])>local
                    and dt(slot['start_at'])>local and self.motor._slot_free(slot['id'])
                    and self.slot_guard(slot))
                message=item['message']
            if not valid or len(message)>4000:
                with self.motor.tx():
                    self.db.execute("UPDATE nexus_outbox SET status='suppressed' WHERE id=?",(item['id'],))
                    self._audit(now,'dispatch_suppressed',item['patient_id'],outbox_id=item['id'])
                continue
            with self.motor.tx():
                self.db.execute('''UPDATE nexus_outbox SET status='simulated',message=?,dispatched_at=?
                    WHERE id=? AND status='queued' ''',(message,now,item['id']))
                self._audit(now,'message_simulated',item['patient_id'],outbox_id=item['id'])
            ref=self.db.execute('SELECT channel_ref FROM contact_routes WHERE patient_id=?',(item['patient_id'],)).fetchone()
            results.append({'outbox_id':item['id'],'channel_ref':ref['channel_ref'],
                            'kind':item['kind'],'message':message,'status':'SIMULADO_NAO_ENVIADO'})
        return {'status':'simulated','simulated_messages':results}

    def receive_demo(self, event_id: str, channel_ref: str, text: str, now: str):
        """Evento ficticio atomico: evita remarcar sem registrar o evento.

        O mesmo event_id com texto diferente e rejeitado. Uma repeticao identica
        devolve o resultado salvo sem reagendar o paciente duas vezes.
        """
        dt(now)
        if not isinstance(event_id,str) or not event_id or len(event_id)>128:
            raise ScheduleError('Identificador de evento de teste invalido')
        if not isinstance(channel_ref,str) or not channel_ref.startswith('demo:'):
            raise ScheduleError('Identidade de canal ficticio invalida')
        if not isinstance(text,str) or len(text)>3000:
            raise ScheduleError('Resposta invalida ou excessivamente longa')
        payload_hash=hashlib.sha256(json.dumps([channel_ref,text],ensure_ascii=False).encode()).hexdigest()
        with self.motor.tx():
            previous=self.db.execute('SELECT * FROM nexus_inbox WHERE event_id=?',(event_id,)).fetchone()
            if previous:
                if previous['channel_ref']!=channel_ref or (previous['payload_hash'] and
                        previous['payload_hash']!=payload_hash):
                    raise ScheduleError('Evento reutilizado com remetente ou conteudo diferente')
                return json.loads(previous['result_json'])
            contact=self.db.execute('SELECT * FROM contact_routes WHERE channel_ref=?',(channel_ref,)).fetchone()
            if not contact:
                raise ScheduleError('Canal ficticio nao reconhecido')
            pid=contact['patient_id']
            choice=text.strip().casefold()
            if choice in ('parar','sair','stop','não me contate','nao me contate'):
                self.authorize_demo_contact(pid,channel_ref,False,now)
                result={'status':'opted_out','message':'Preferência registrada. Não enviaremos novos convites.'}
            elif not contact['authorized']:
                result={'status':'blocked','message':'Contato sem autorização.'}
            else:
                active=self.db.execute("""SELECT o.* FROM nexus_outbox o WHERE o.patient_id=?
                    AND o.status='simulated' ORDER BY o.id DESC""",(pid,)).fetchall()
                item=None
                for candidate in active:
                    table='choice_proposals' if candidate['kind']=='early' else 'offers'
                    status=self.db.execute(f'SELECT status FROM {table} WHERE id=?',(candidate['ref_id'],)).fetchone()
                    if status and status['status']=='pending':
                        item=candidate;break
                if not item:
                    result={'status':'no_pending','message':'Não há convite ativo. Sua agenda permanece inalterada.'}
                elif item['kind']=='early':
                    result=self.menu.process_message(event_id=event_id,proposal_id=item['ref_id'],
                        patient_id=pid,text=text,now=now)
                    if result['status']=='accepted':
                        # A vaga antiga e a vaga geradora da oferta podem ser distintas.
                        for vacancy in dict.fromkeys([result['freed_slot_id'],item['trigger_slot_id']]):
                            if vacancy!=result['new_slot_id']:
                                self.queue_for_vacancy(vacancy,now)
                    elif result['status']=='declined':
                        self.queue_for_vacancy(item['trigger_slot_id'],now)
                else:
                    if choice in ('sim','s','yes','1'):
                        slot = self.motor._slot(self.db.execute('SELECT slot_id FROM offers WHERE id=?',(item['ref_id'],)).fetchone()['slot_id'])
                        if not self.slot_guard(slot):
                            result={'status':'unavailable_choice','message':'A vaga nao esta mais livre na agenda externa. Consulta mantida.'}
                        else:
                            result=self.motor.answer_offer(item['ref_id'],True,now)
                    elif choice in ('nao','não','n','2'):
                        result=self.motor.answer_offer(item['ref_id'],False,now)
                        self.queue_for_vacancy(item['trigger_slot_id'],now)
                    else:
                        result={'status':'needs_clarification','message':'Responda SIM ou NÃO; agendamento mantido.'}
            self.db.execute("""INSERT INTO nexus_inbox(event_id,channel_ref,result_json,payload_hash)
                VALUES (?,?,?,?)""",(event_id,channel_ref,json.dumps(result,ensure_ascii=False),payload_hash))
            self._audit(now,'reply_processed',pid,event_id=event_id,status=result['status'])
            return result

    def scan_open_slots(self, now: str, max_slots: int = 100):
        """Varredura MANUAL de vagas futuras nao ocupadas, inclusive apos reinicio.

        Reexamina a agenda do SQLite, sem enviar mensagem. Convites ativos sao
        reaproveitados; a rotina pode rodar novamente sem duplicar sua fila.
        """
        current=dt(now)
        if type(max_slots) is not int or not 1<=max_slots<=500:
            raise ScheduleError('max_slots deve estar entre 1 e 500')
        future=[dict(slot) for slot in self.db.execute('SELECT * FROM slots').fetchall()
                if dt(slot['start_at'])>current and self.motor._slot_free(slot['id'])]
        future.sort(key=lambda s:(dt(s['start_at']),s['id']))
        checked=[]
        for slot in future[:max_slots]:
            result=self.queue_for_vacancy(slot['id'],now)
            checked.append({'slot_id':slot['id'],'status':result['status']})
        return {'slots_checked':len(checked),
                'new_invites':sum(s['status'] in ('early_queued','waitlist_queued') for s in checked),
                'items':checked}

    def tick_demo(self, now: str, max_slots: int = 100):
        """Executa UMA rodada LOCAL de recuperacao, varredura e simulacao.

        Nao cria agendamento recorrente, processo em background ou rede externa.
        """
        recovered=self.reconcile(now)
        scan=self.scan_open_slots(now,max_slots)
        delivery=self.dispatch_demo(now)
        return {'recovery':recovered,'scan':scan,'dispatch':delivery}

    def reconcile(self, now: str):
        """Varredura MANUAL de convites vencidos; reenfileira proximo elegivel.

        Nao e worker em execucao permanente. Execucao repetida e segura para
        a fila de saida, e nao altera agendamentos de pacientes.
        """
        current=dt(now)
        to_retry=[]
        with self.motor.tx():
            for table,kind in (('choice_proposals','early'),('offers','waitlist')):
                for p in self.db.execute(f"SELECT id,expires_at FROM {table} WHERE status='pending'").fetchall():
                    if current<dt(p['expires_at']):
                        continue
                    self.db.execute(f"UPDATE {table} SET status='expired' WHERE id=?",(p['id'],))
                    for o in self.db.execute('SELECT * FROM nexus_outbox WHERE kind=? AND ref_id=?',
                                             (kind,p['id'])).fetchall():
                        if o['status']=='queued':
                            self.db.execute("UPDATE nexus_outbox SET status='suppressed' WHERE id=?",(o['id'],))
                        to_retry.append(o['trigger_slot_id'])
                        self._audit(now,'proposal_expired',o['patient_id'],kind=kind,ref_id=p['id'])
        attempts=[]
        for slot_id in dict.fromkeys(to_retry):
            result=self.queue_for_vacancy(slot_id,now)
            attempts.append({'slot_id':slot_id,'result':result['status']})
        return {'expired_invites':len(to_retry),'vacancies_checked':attempts}

    def audit_summary(self):
        return {'queued':self.db.execute("SELECT COUNT(*) FROM nexus_outbox WHERE status='queued'").fetchone()[0],
                'simulated_not_sent':self.db.execute("SELECT COUNT(*) FROM nexus_outbox WHERE status='simulated'").fetchone()[0],
                'suppressed':self.db.execute("SELECT COUNT(*) FROM nexus_outbox WHERE status='suppressed'").fetchone()[0],
                'replies_unique':self.db.execute('SELECT COUNT(*) FROM nexus_inbox').fetchone()[0],
                'audit_entries':self.db.execute('SELECT COUNT(*) FROM nexus_audit').fetchone()[0],
                'attended_from_waitlist':self.motor.report()['concluded_from_waitlist']}
