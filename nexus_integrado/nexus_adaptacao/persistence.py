"""Armazenamento local do NEXUS: somente identificadores e indicadores fictícios.

Não armazena nomes, telefones ou dados clínicos. Ainda não é uma camada
aprovada para produção: falta autenticação multi-tenant, criptografia,
retencao, operações de agendamento transacionais e revisão LGPD.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from typing import Iterable

from .dashboard import OperationalEvent, SlotState, build_report, _money

UTC = timezone.utc
SCHEMA_VERSION = 1


class EventConflict(ValueError):
    """O ID recebido já existe com informações diferentes."""


def as_utc(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Carimbo de data e hora precisa ter fuso horário')
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def parse_stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    as_utc(parsed)
    return parsed


def _event_data(e: OperationalEvent) -> dict:
    money = _money(e.value_brl)
    return {
        'event_id': e.event_id, 'clinic_id': e.clinic_id,
        'occurred_at': as_utc(e.occurred_at), 'kind': e.kind,
        'specialty': e.specialty, 'booking_ref': e.booking_ref,
        'origin': e.origin, 'value_brl': str(money) if money is not None else None,
    }


def _hash_event(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class NexusStore:
    """SQLite local com escritas transacionais, registro imutável e isolamento explícito por clínica."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fresh = not self.path.exists()
        self._init_schema()
        if fresh:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=10.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA busy_timeout = 10000')
            connection.execute('PRAGMA foreign_keys = ON')
            with connection:
                yield connection
        finally:
            connection.close()

    def _init_schema(self):
        with self._connect() as db:
            db.execute('PRAGMA journal_mode = WAL')
            v = db.execute('PRAGMA user_version').fetchone()[0]
            if v not in (0, SCHEMA_VERSION):
                raise RuntimeError(f'Esquema de banco não suportado: {v}')
            db.executescript('''
            CREATE TABLE IF NOT EXISTS operational_events (
              clinic_id TEXT NOT NULL,
              event_id TEXT NOT NULL,
              occurred_at TEXT NOT NULL,
              kind TEXT NOT NULL,
              specialty TEXT NOT NULL,
              booking_ref TEXT,
              origin TEXT,
              value_brl TEXT,
              fingerprint TEXT NOT NULL,
              PRIMARY KEY (clinic_id, event_id)
            );
            CREATE INDEX IF NOT EXISTS idx_nexus_events_scope
              ON operational_events(clinic_id, specialty, occurred_at);
            CREATE TABLE IF NOT EXISTS slot_snapshots (
              clinic_id TEXT NOT NULL,
              specialty TEXT NOT NULL,
              slot_id TEXT NOT NULL,
              slot_start TEXT NOT NULL,
              state TEXT NOT NULL,
              PRIMARY KEY(clinic_id, specialty, slot_id)
            );
            CREATE INDEX IF NOT EXISTS idx_nexus_slots_scope
              ON slot_snapshots(clinic_id, specialty, slot_start);
            CREATE TABLE IF NOT EXISTS snapshot_metadata (
              clinic_id TEXT NOT NULL,
              specialty TEXT NOT NULL,
              observed_at TEXT NOT NULL,
              PRIMARY KEY(clinic_id, specialty)
            );
            PRAGMA user_version = 1;
            ''')

    def append_event(self, event: OperationalEvent) -> bool:
        # True para primeira gravação; False para reenvio idêntico.
        return self.append_events([event]) == 1

    def append_events(self, events: Iterable[OperationalEvent]) -> int:
        # O lote é atômico: qualquer conflito reverte todas as inserções do lote.
        payload = [_event_data(e) for e in events]
        added = 0
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for data in payload:
                fingerprint = _hash_event(data)
                cur = db.execute('''
                    INSERT OR IGNORE INTO operational_events
                    (clinic_id,event_id,occurred_at,kind,specialty,booking_ref,origin,value_brl,fingerprint)
                    VALUES (:clinic_id,:event_id,:occurred_at,:kind,:specialty,:booking_ref,:origin,:value_brl,:fingerprint)
                ''', dict(data, fingerprint=fingerprint))
                if cur.rowcount == 1:
                    added += 1
                    continue
                existing = db.execute('SELECT fingerprint FROM operational_events WHERE clinic_id=? AND event_id=?',
                                      (data['clinic_id'], data['event_id'])).fetchone()
                if existing is None or existing['fingerprint'] != fingerprint:
                    raise EventConflict('Mesmo event_id reapresentado com conteúdo diferente')
        return added

    def replace_snapshot(self, *, clinic_id: str, specialty: str,
                         slots: Iterable[SlotState], observed_at: datetime) -> int:
        """Substitui exatamente um recorte (clínica+área), numa única transação.

        Snapshot vazio é válido e remove o antigo; NUNCA substitui de outras clínicas.
        """
        if not clinic_id or not specialty:
            raise ValueError('Identificação da clínica e especialidade obrigatória')
        observed = as_utc(observed_at)
        batch = list(slots)
        identifiers: set[str] = set()
        rows = []
        for slot in batch:
            if slot.clinic_id != clinic_id or slot.specialty != specialty:
                raise ValueError('Snapshot contém outra clínica ou especialidade')
            if slot.slot_id in identifiers:
                raise ValueError('slot_id duplicado no snapshot')
            identifiers.add(slot.slot_id)
            rows.append((clinic_id,specialty,slot.slot_id,as_utc(slot.start),slot.state))
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT observed_at FROM snapshot_metadata WHERE clinic_id=? AND specialty=?',
                                  (clinic_id,specialty)).fetchone()
            if previous and observed < previous['observed_at']:
                raise ValueError('Snapshot antigo não pode sobrescrever o mais recente')
            if previous and observed == previous['observed_at']:
                old=db.execute('''SELECT clinic_id,specialty,slot_id,slot_start,state FROM slot_snapshots
                                  WHERE clinic_id=? AND specialty=?''', (clinic_id,specialty)).fetchall()
                previous_rows=[tuple(r) for r in old]
                if sorted(previous_rows)==sorted(rows):
                    return len(batch)  # replay exatamente igual é idempotente
                raise ValueError('Snapshot com mesmo timestamp e conteúdo divergente')
            db.execute('DELETE FROM slot_snapshots WHERE clinic_id=? AND specialty=?', (clinic_id,specialty))
            db.executemany('''INSERT INTO slot_snapshots(clinic_id,specialty,slot_id,slot_start,state)
                              VALUES (?,?,?,?,?)''', rows)
            db.execute('''INSERT INTO snapshot_metadata(clinic_id,specialty,observed_at)
                          VALUES(?,?,?) ON CONFLICT(clinic_id,specialty) DO UPDATE SET observed_at=excluded.observed_at''',
                       (clinic_id,specialty,observed))
        return len(batch)

    def specialties(self, *, clinic_id: str) -> list[str]:
        if not clinic_id:
            raise ValueError('Clínica obrigatória')
        with self._connect() as db:
            rows = db.execute('''SELECT specialty FROM operational_events WHERE clinic_id=?
                                 UNION SELECT specialty FROM snapshot_metadata WHERE clinic_id=?
                                 ORDER BY specialty''',(clinic_id,clinic_id)).fetchall()
            return [r['specialty'] for r in rows]

    def report(self, *, clinic_id: str, end: datetime, days: int = 30,
               specialty: str | None = None,
               snapshot_horizon_days: int = 7,
               stale_minutes: int = 15) -> dict:
        """Eventos históricos nos últimos dias + fotografia FUTURA das vagas.

        Dados de outra clínica nunca são retornados. Não expõe nomes/telefones.
        """
        if not clinic_id:
            raise ValueError('Clínica obrigatória')
        if not (1 <= days <= 366) or not (1 <= snapshot_horizon_days <= 90) or stale_minutes < 1:
            raise ValueError('Janela de relatório inválida')
        until = parse_stamp(as_utc(end))
        since = until - timedelta(days=days)
        horizon = until + timedelta(days=snapshot_horizon_days)
        cond = ' AND specialty=?' if specialty is not None else ''
        args = (clinic_id, as_utc(since), as_utc(until)) + ((specialty,) if specialty is not None else ())
        with self._connect() as db:
            db.execute('BEGIN')
            evrows = db.execute('''SELECT * FROM operational_events
                                   WHERE clinic_id=? AND occurred_at>=? AND occurred_at<?'''+cond+'''
                                   ORDER BY occurred_at,event_id''', args).fetchall()
            slotargs = (clinic_id, as_utc(until), as_utc(horizon))+((specialty,) if specialty is not None else ())
            slrows = db.execute('''SELECT * FROM slot_snapshots
                                   WHERE clinic_id=? AND slot_start>=? AND slot_start<?'''+cond+'''
                                   ORDER BY slot_start,slot_id''',slotargs).fetchall()
            metaargs=(clinic_id,) + ((specialty,) if specialty is not None else ())
            metarows=db.execute('''SELECT specialty,observed_at FROM snapshot_metadata WHERE clinic_id=?'''+cond,
                                metaargs).fetchall()
        events = [OperationalEvent(r['event_id'],r['clinic_id'],parse_stamp(r['occurred_at']),
                                   r['kind'],r['specialty'],r['booking_ref'],r['origin'],r['value_brl']) for r in evrows]
        slots = [SlotState(r['slot_id'],r['clinic_id'],parse_stamp(r['slot_start']),r['specialty'],r['state']) for r in slrows]
        report = build_report(events, [], clinic_id=clinic_id, start=since, end=until, specialty=specialty)
        # Vagas futuras são contadas fora da janela histórica dos eventos.
        current = build_report([], slots, clinic_id=clinic_id, start=until, end=horizon, specialty=specialty)
        for key in ('free_slots','occupied_slots','blocked_slots','slots_sampled'):
            report[key] = current[key]
        dates = [parse_stamp(m['observed_at']) for m in metarows]
        is_stale = (not dates or any(until - dt > timedelta(minutes=stale_minutes) for dt in dates)
                    or any(dt > until + timedelta(minutes=1) for dt in dates))
        report.update({
            'snapshot_as_of': min(dates).isoformat() if dates else None,
            'snapshot_missing': not bool(dates),
            'snapshot_stale': is_stale,
            'snapshot_horizon_days': snapshot_horizon_days,
            'source': 'sqlite-local-ficticio',
            'demo_only': True,
            'automated_sync_enabled': False,
            'notes': [
                'Protótipo local alimentado por dados fictícios; não conectado ao Google.',
                'Encaixes novos e antecipações são contagens diferentes; antecipações não geram receita adicional por si.',
                'Valor bruto potencial não é receita realizada nem lucro líquido.',
                'Horários livres são amostras do snapshot local; não garantem vagas disponíveis.',
                'Snapshot ausente ou antigo requer atualização antes de qualquer oferta.',
            ],
        })
        return report
