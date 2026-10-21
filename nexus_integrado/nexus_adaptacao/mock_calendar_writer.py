"""Provedor EXCLUSIVAMENTE SIMULADO de gravações protegidas com SQLite.

Não contém HTTP, OAuth, endpoints Google, envio de mensagens nem dados clínicos.
Modela revisão CAS do calendário, versão do evento, idempotência persistente e
transação atômica. Isto NÃO elimina a lacuna entre commits Google e SQLite.
"""
from __future__ import annotations

import hashlib
from contextlib import closing
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .rules import _ensure_aware, _overlap


class CalendarWriteConflict(RuntimeError):
    """Conflito entre revisão, eventos ou solicitações; reconsultar antes de tentar."""


class CalendarWriteRejected(ValueError):
    """Dados de simulação inválidos ou reuso de idempotência incompatível."""


@dataclass(frozen=True)
class MockWriteReceipt:
    event_id: str
    revision: int
    event_version: int
    simulated: bool = True
    google_written: bool = False


class SQLiteMockCalendar:
    """Um banco separado: 100% de teste. Não conectar dados de pacientes reais."""
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        Path(self.path).touch(mode=0o600, exist_ok=True)
        if os.name == 'posix':
            os.chmod(self.path, 0o600)
        with closing(self._connect()) as conn, conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS mock_revisions (
               calendar_id TEXT PRIMARY KEY, revision INTEGER NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS mock_events (
               calendar_id TEXT NOT NULL, event_id TEXT NOT NULL,
               professional_id TEXT NOT NULL, unit_id TEXT NOT NULL,
               starts TEXT NOT NULL, ends TEXT NOT NULL, version INTEGER NOT NULL,
               active INTEGER NOT NULL,
               PRIMARY KEY(calendar_id,event_id))''')
            conn.execute('''CREATE TABLE IF NOT EXISTS mock_operations (
               calendar_id TEXT NOT NULL, idem_key TEXT NOT NULL,
               fingerprint TEXT NOT NULL, receipt TEXT NOT NULL,
               PRIMARY KEY(calendar_id,idem_key))''')
            # Explicit calendar ownership avoids false collisions across tenants
            # whose local professional IDs happen to be identical. Unscoped
            # legacy events remain conservatively conflicting.
            conn.execute('''CREATE TABLE IF NOT EXISTS mock_calendar_scopes (
               calendar_id TEXT PRIMARY KEY, clinic_id TEXT NOT NULL)''')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=20)

    @staticmethod
    def _valid_id(value):
        if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.strip():
            raise CalendarWriteRejected('Identificador obrigatório e limitado')
        return value

    @staticmethod
    def _revision(value):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise CalendarWriteRejected('Revisão inválida')

    def revision(self, calendar_id):
        self._valid_id(calendar_id)
        with closing(self._connect()) as db:
            row = db.execute('SELECT revision FROM mock_revisions WHERE calendar_id=?',
                             (calendar_id,)).fetchone()
        return row[0] if row else 0

    def events(self, calendar_id):
        self._valid_id(calendar_id)
        with closing(self._connect()) as db:
            return tuple(db.execute('''SELECT event_id,professional_id,unit_id,starts,ends,version
                FROM mock_events WHERE calendar_id=? AND active=1 ORDER BY starts,event_id''',
                (calendar_id,)).fetchall())

    def event_state(self, calendar_id, event_id):
        """Read one mock event including tombstones for saga verification.

        This is a local SQLite inspection, not a Google read/transaction lock.
        """
        self._valid_id(calendar_id)
        self._valid_id(event_id)
        with closing(self._connect()) as db:
            return db.execute('''SELECT professional_id,unit_id,starts,ends,version,active
                FROM mock_events WHERE calendar_id=? AND event_id=?''',
                (calendar_id,event_id)).fetchone()

    def change(self, *, operation, calendar_id, event_id, professional_id,
               unit_id, start, end, idempotency_key, expected_revision,
               expected_event_version=None, fail_before_commit=False,
               clinic_id=None):
        """Cria, move ou cancela um evento fictício se a versão esperada valer.

        A validação de revisão acontece NA MESMA transação que a escrita.
        Repetir o mesmo idempotency_key com payload igual retorna o recibo
        anterior, mesmo se a revisão mudou. Uma chave com payload distinto falha.
        """
        if operation not in ('create','move','cancel'):
            raise CalendarWriteRejected('Operação não suportada')
        for field in (calendar_id, event_id, professional_id, unit_id, idempotency_key):
            self._valid_id(field)
        if clinic_id is not None:
            self._valid_id(clinic_id)
        _ensure_aware(start); _ensure_aware(end)
        if start >= end:
            raise CalendarWriteRejected('Intervalo inválido')
        self._revision(expected_revision)
        if expected_event_version is not None:
            self._revision(expected_event_version)
        if operation == 'create' and expected_event_version is not None:
            raise CalendarWriteRejected('Versão de evento inesperada na criação')
        if operation != 'create' and expected_event_version is None:
            raise CalendarWriteRejected('Versão esperada do evento obrigatória')
        params = [operation, calendar_id, event_id, professional_id, unit_id,
                  start.isoformat(), end.isoformat(), expected_revision, expected_event_version]
        fingerprint = hashlib.sha256(json.dumps(params, separators=(',', ':')).encode()).hexdigest()
        db = self._connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            scope_row = db.execute('''SELECT clinic_id FROM mock_calendar_scopes
                WHERE calendar_id=?''', (calendar_id,)).fetchone()
            if scope_row and clinic_id is not None and scope_row[0] != clinic_id:
                raise CalendarWriteRejected('Calendar belongs to another clinic')
            effective_clinic = scope_row[0] if scope_row else clinic_id
            if not scope_row and clinic_id is not None:
                # Same transaction as the write: failed operations cannot
                # establish a phantom calendar/clinic ownership binding.
                # Refuse claiming a legacy calendar containing unknown events.
                existing_unscoped = db.execute('''SELECT 1 FROM mock_events
                    WHERE calendar_id=? LIMIT 1''', (calendar_id,)).fetchone()
                if existing_unscoped:
                    raise CalendarWriteRejected('Legacy calendar requires manual scope review')
                db.execute('''INSERT INTO mock_calendar_scopes VALUES (?,?)''',
                           (calendar_id, clinic_id))
            prior = db.execute('SELECT fingerprint,receipt FROM mock_operations WHERE calendar_id=? AND idem_key=?',
                               (calendar_id,idempotency_key)).fetchone()
            if prior:
                if prior[0] != fingerprint:
                    raise CalendarWriteRejected('Chave de idempotência reutilizada com operação diferente')
                r = json.loads(prior[1])
                db.commit()
                return MockWriteReceipt(**r)
            row = db.execute('SELECT revision FROM mock_revisions WHERE calendar_id=?',
                             (calendar_id,)).fetchone()
            rev = row[0] if row else 0
            if rev != expected_revision:
                raise CalendarWriteConflict('Revisão externa mudou; nova leitura exigida')
            existing = db.execute('''SELECT professional_id,unit_id,starts,ends,version,active
                FROM mock_events WHERE calendar_id=? AND event_id=?''',
                (calendar_id,event_id)).fetchone()
            if operation == 'create':
                if existing:
                    raise CalendarWriteConflict('Identificador do evento já existe')
                event_version = 1
            else:
                if not existing or not existing[5]:
                    raise CalendarWriteConflict('Evento ausente ou cancelado')
                if existing[4] != expected_event_version:
                    raise CalendarWriteConflict('Versão do evento mudou')
                if existing[0] != professional_id or existing[1] != unit_id:
                    raise CalendarWriteConflict('Profissional ou unidade do evento mudou')
                # A cancellation must target EXACTLY the event originally
                # committed, including its time interval. Otherwise an old or
                # corrupted cancellation command could delete a different
                # appointment and discover the drift only *after* the write.
                # Move operations intentionally supply a NEW interval.
                if operation == 'cancel' and (
                        existing[2] != start.isoformat() or
                        existing[3] != end.isoformat()):
                    raise CalendarWriteConflict('Intervalo original do cancelamento mudou')
                event_version = existing[4] + 1
            if operation != 'cancel':
                # Exigir não apenas calendário igual, mas o mesmo profissional
                # ou recurso de unidade compartilhado entre os calendários mock.
                for (cal, eid, prof, unit, starts, ends, other_clinic) in db.execute('''
                    SELECT e.calendar_id,e.event_id,e.professional_id,e.unit_id,
                           e.starts,e.ends,sc.clinic_id
                    FROM mock_events e LEFT JOIN mock_calendar_scopes sc
                      ON e.calendar_id=sc.calendar_id WHERE e.active=1'''):
                    if cal == calendar_id and eid == event_id:
                        continue
                    # Never infer shared professionals from tenant-local IDs:
                    # distinct verified clinic scopes are independent.
                    # An unknown legacy scope conflicts conservatively.
                    if (effective_clinic is not None and other_clinic is not None
                            and effective_clinic != other_clinic):
                        continue
                    if (prof == professional_id or (cal == calendar_id and unit == unit_id)) and \
                            _overlap(start, end, datetime.fromisoformat(starts), datetime.fromisoformat(ends)):
                        raise CalendarWriteConflict('Horário ocupado por evento concorrente')
            new_rev = rev + 1
            if operation == 'create':
                db.execute('''INSERT INTO mock_events VALUES (?,?,?,?,?,?,?,1)''',
                           (calendar_id,event_id,professional_id,unit_id,start.isoformat(),end.isoformat(),event_version))
            elif operation == 'move':
                db.execute('''UPDATE mock_events SET starts=?,ends=?,version=?
                    WHERE calendar_id=? AND event_id=?''',
                    (start.isoformat(),end.isoformat(),event_version,calendar_id,event_id))
            else:
                db.execute('''UPDATE mock_events SET active=0,version=?
                    WHERE calendar_id=? AND event_id=?''',
                    (event_version,calendar_id,event_id))
            db.execute('''INSERT INTO mock_revisions (calendar_id,revision) VALUES (?,?)
               ON CONFLICT(calendar_id) DO UPDATE SET revision=excluded.revision''',
               (calendar_id,new_rev))
            receipt = MockWriteReceipt(event_id,new_rev,event_version)
            db.execute('''INSERT INTO mock_operations VALUES (?,?,?,?)''',
                       (calendar_id,idempotency_key,fingerprint,json.dumps(receipt.__dict__)))
            if fail_before_commit:
                raise OSError('Falha simulada antes do commit')
            db.commit()
            return receipt
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
