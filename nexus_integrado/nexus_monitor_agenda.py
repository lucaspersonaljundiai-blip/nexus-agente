"""NEXUS Dentário v0.6 — detecção de mudanças no Google Agenda, SOMENTE LEITURA.

- Trabalha com snapshots COMPLETOS de uma janela fixa (não usa syncToken).
- Primeira varredura cria a linha de base; nunca anuncia mudança inicial.
- Após varreduras completas posteriores, gera avisos internos para revisão.
- Um evento ausente NÃO significa necessariamente consulta cancelada.
- Nunca altera consultas, nem publica mensagens, nem faz inferências clínicas.
- Salva somente hash de IDs de eventos, estado e períodos, não nome/descrição.
- Dados devem ser fictícios até auditoria de privacidade e controle de acesso.

Executar poll() manualmente em um processo de teste; NÃO há worker em background.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from nexus_engine import ScheduleError, dt


class MonitorAgenda:
    def __init__(self, google, db_path: str | Path = ':memory:', *, max_pages: int = 20):
        """google: GoogleCalendarSomenteLeitura; requer provider->calendar_id explícito."""
        if not (1 <= max_pages <= 100):
            raise ScheduleError('Limite de páginas fora dos limites')
        self.google = google
        self.max_pages = max_pages
        self.db = sqlite3.connect(str(db_path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA busy_timeout=10000')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS monitor_base (
                calendar_id TEXT PRIMARY KEY, window_start TEXT NOT NULL,
                window_end TEXT NOT NULL, last_poll TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monitor_events (
                calendar_id TEXT NOT NULL, event_key TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('busy','free','cancelled')),
                starts TEXT, ends TEXT,
                PRIMARY KEY(calendar_id,event_key),
                FOREIGN KEY(calendar_id) REFERENCES monitor_base(calendar_id)
            );
            CREATE TABLE IF NOT EXISTS monitor_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                calendar_id TEXT NOT NULL, event_key TEXT NOT NULL,
                category TEXT NOT NULL,
                old_starts TEXT, old_ends TEXT, new_starts TEXT, new_ends TEXT,
                detected_at TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(review_status IN ('pending','reviewed','dismissed'))
            );
        ''')

    @staticmethod
    def _key(calendar_id: str, event_id: str) -> str:
        return hashlib.sha256((calendar_id + '\0' + event_id).encode('utf-8')).hexdigest()

    def _snapshot_calendar(self, calendar_id: str, begin: str, end: str):
        query = {'timeMin':begin,'timeMax':end,'singleEvents':'true',
                 'showDeleted':'true','maxResults':'2500'}
        visited = set()
        snapshot = {}
        for _ in range(self.max_pages):
            # Usamos a função GET da v0.5; exceção aborta a varredura por inteiro.
            page = self.google.fetch_page(calendar_id, dict(query))
            if not isinstance(page, dict) or not isinstance(page.get('items'), list):
                raise ScheduleError('Página da agenda ausente/incompleta — nenhuma mudança aceita')
            for item in page['items']:
                if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id']:
                    raise ScheduleError('Evento externo sem identificador — varredura bloqueada')
                event_key = self._key(calendar_id, item['id'])
                if item.get('status') == 'cancelled':
                    state = {'status':'cancelled','starts':None,'ends':None}
                else:
                    if 'start' not in item or 'end' not in item:
                        raise ScheduleError('Evento sem horários completos — varredura bloqueada')
                    starts = self.google._stamp(item['start']).isoformat()
                    ends = self.google._stamp(item['end']).isoformat()
                    if dt(starts) >= dt(ends):
                        raise ScheduleError('Evento externo com intervalo inválido')
                    state = {'status':'free' if item.get('transparency') == 'transparent' else 'busy',
                             'starts':starts, 'ends':ends}
                if event_key in snapshot:
                    raise ScheduleError('Evento duplicado entre páginas — varredura bloqueada')
                snapshot[event_key] = state
            token = page.get('nextPageToken')
            if not token:
                return snapshot
            if not isinstance(token, str) or token in visited:
                raise ScheduleError('Paginação externa inválida — varredura bloqueada')
            visited.add(token)
            query['pageToken'] = token
        raise ScheduleError('Limite de páginas: varredura incompleta — nenhuma mudança aceita')

    @staticmethod
    def _category(old, new):
        if old is None and new is not None:
            return 'novo_bloqueio' if new['status'] == 'busy' else None
        if new is None:
            return 'evento_saiu_da_janela' if old['status'] == 'busy' else None
        if old == new:
            return None
        if old['status'] == 'busy' and new['status'] == 'cancelled':
            return 'cancelamento_sinalizado'
        if old['status'] == 'busy' and new['status'] == 'free':
            return 'evento_agora_transparente'
        if old['status'] != 'busy' and new['status'] == 'busy':
            return 'novo_bloqueio'
        if old['status'] == 'busy' and new['status'] == 'busy':
            if old['starts'] != new['starts'] or old['ends'] != new['ends']:
                return 'horario_alterado'
        return None

    def poll(self, now: str, window_start: str, window_end: str) -> dict[str, Any]:
        """Uma varredura manual, sem execução contínua nem efeitos na agenda.

        Respostas de TODAS as agendas devem estar completas antes de gravar mudanças.
        A janela precisa permanecer idêntica ao longo das varreduras para
        que uma mudança de janela não gere falsos 'cancelamentos'.
        """
        dt(now)
        if dt(window_start) >= dt(window_end):
            raise ScheduleError('Janela de acompanhamento inválida')
        calendar_ids = sorted(set(self.google.mapping.values()))
        if not calendar_ids:
            raise ScheduleError('Nenhuma agenda configurada')
        # Abortar ANTES de qualquer leitura/mutação se alguém trocou a janela.
        for cal in calendar_ids:
            base = self.db.execute('SELECT * FROM monitor_base WHERE calendar_id=?', (cal,)).fetchone()
            if base and (base['window_start'] != window_start or base['window_end'] != window_end):
                raise ScheduleError('Janela diferente da linha de base; configure novo monitor')
        fetched = {cal:self._snapshot_calendar(cal,window_start,window_end) for cal in calendar_ids}
        alerts = []
        initialized = []
        self.db.execute('BEGIN IMMEDIATE')
        try:
            for cal in calendar_ids:
                old = {r['event_key']:dict(status=r['status'],starts=r['starts'],ends=r['ends'])
                       for r in self.db.execute('SELECT * FROM monitor_events WHERE calendar_id=?',(cal,))}
                base = self.db.execute('SELECT * FROM monitor_base WHERE calendar_id=?',(cal,)).fetchone()
                new = fetched[cal]
                if base is None:
                    initialized.append(cal)
                    self.db.execute('INSERT INTO monitor_base VALUES (?,?,?,?)',
                                    (cal,window_start,window_end,now))
                else:
                    for event_key in sorted(set(old) | set(new)):
                        prev = old.get(event_key)
                        curr = new.get(event_key)
                        category = self._category(prev,curr)
                        if not category:
                            continue
                        self.db.execute('''INSERT INTO monitor_alerts
                            (calendar_id,event_key,category,old_starts,old_ends,
                             new_starts,new_ends,detected_at) VALUES (?,?,?,?,?,?,?,?)''',
                            (cal,event_key,category,prev['starts'] if prev else None,
                             prev['ends'] if prev else None, curr['starts'] if curr else None,
                             curr['ends'] if curr else None,now))
                        alert_id = self.db.execute('SELECT last_insert_rowid()').fetchone()[0]
                        alerts.append({'alert_id':alert_id,'calendar_id':cal,'category':category,
                                       'old_start':prev['starts'] if prev else None,
                                       'new_start':curr['starts'] if curr else None,
                                       'status':'revisao_humana_obrigatoria'})
                    self.db.execute('UPDATE monitor_base SET last_poll=? WHERE calendar_id=?',(now,cal))
                self.db.execute('DELETE FROM monitor_events WHERE calendar_id=?',(cal,))
                self.db.executemany('''INSERT INTO monitor_events
                    (calendar_id,event_key,status,starts,ends) VALUES (?,?,?,?,?)''',
                    [(cal,key,rec['status'],rec['starts'],rec['ends']) for key,rec in new.items()])
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise
        return {'agendas_verificadas':len(calendar_ids), 'novas_linhas_de_base':len(initialized),
                'alteracoes_detectadas':len(alerts), 'alertas':alerts,
                'mensagens_enviadas':0,'consultas_alteradas':0}

    def pending_alerts(self):
        return [dict(row) for row in self.db.execute('''SELECT id,calendar_id,category,
               old_starts,old_ends,new_starts,new_ends,detected_at,review_status
               FROM monitor_alerts WHERE review_status='pending' ORDER BY id''')]

    def set_review_status(self, alert_id: int, new_status: str) -> bool:
        if new_status not in ('reviewed','dismissed'):
            raise ScheduleError('Estado inválido para revisão')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            n=self.db.execute('UPDATE monitor_alerts SET review_status=? WHERE id=? AND review_status=?',
                              (new_status,alert_id,'pending')).rowcount
            self.db.execute('COMMIT')
            return n == 1
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def close(self):
        self.db.close()
