"""Durable LOCAL pilot: existing scheduling rules inside a SQLite transaction.

No Google writes or messaging. One complete state row per clinic; suitable for
small pilot workloads, not distributed production. Public mutations must use
agenda methods or `with agenda.lock:`. Never modify exposed dicts without it.
"""
from __future__ import annotations
import dataclasses
import json
import os
from pathlib import Path
import sqlite3
from threading import RLock
from datetime import datetime

from . import rules, workflow

_TYPES = {cls.__name__: cls for cls in (
    rules.ServiceProfile, rules.Practitioner, rules.Slot, rules.Appointment,
    workflow.ClientPreference, workflow.Booking, workflow.Offer, workflow.AuditEntry,
)}
_FIELDS = frozenset({
    'services', 'practitioners', 'slots', 'patients', 'bookings',
    'external_blockers', 'internal_holds', 'offers', 'attempted', 'audit',
    '_offer_sequence', '_booking_sequence',
})


def _encode(value):
    if dataclasses.is_dataclass(value):
        return {'type': type(value).__name__, 'fields': {
            f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}}
    if isinstance(value, datetime):
        rules._ensure_aware(value)
        return {'type': 'datetime', 'value': value.isoformat()}
    if isinstance(value, dict):
        return {'type': 'dict', 'items': [[_encode(k), _encode(v)] for k, v in value.items()]}
    for cls, tag in ((frozenset, 'frozenset'), (set, 'set'), (tuple, 'tuple'), (list, 'list')):
        if isinstance(value, cls):
            return {'type': tag, 'items': [_encode(v) for v in value]}
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError('Unsupported scheduling state')


def _decode(value):
    if not isinstance(value, dict):
        return value
    tag = value['type']
    if tag == 'datetime':
        result = datetime.fromisoformat(value['value'])
        rules._ensure_aware(result)
        return result
    if tag == 'dict':
        return {_decode(k): _decode(v) for k, v in value['items']}
    if tag in ('frozenset', 'set', 'tuple', 'list'):
        cls = {'frozenset': frozenset, 'set': set, 'tuple': tuple, 'list': list}[tag]
        return cls(_decode(v) for v in value['items'])
    if tag not in _TYPES:
        raise ValueError('Unknown scheduling record type')
    return _TYPES[tag](**{k: _decode(v) for k, v in value['fields'].items()})


def _dump(agenda):
    return json.dumps({k: _encode(getattr(agenda, k)) for k in sorted(_FIELDS)},
                      ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _load(agenda, payload):
    data = json.loads(payload)
    # Backward-compatible opening of 940-test files that had no internal holds.
    if set(data) == _FIELDS - {'internal_holds'}:
        data['internal_holds'] = _encode({})
    if set(data) != _FIELDS:
        raise ValueError('Unsupported scheduling state schema')
    state = {k: _decode(v) for k, v in data.items()}
    for k, v in state.items():
        setattr(agenda, k, v)


class _TransactionLock:
    def __init__(self, agenda, path, clinic_id):
        self.agenda, self.path, self.clinic_id = agenda, path, clinic_id
        self.mutex = RLock()
        self.depth = 0
        self.failed = False

    def __enter__(self):
        self.mutex.acquire()
        try:
            if self.depth == 0:
                self.db = sqlite3.connect(self.path, timeout=15)
                self.db.execute('BEGIN IMMEDIATE')
                row = self.db.execute('SELECT payload, version FROM agenda_state WHERE clinic_id=?',
                                      (self.clinic_id,)).fetchone()
                if row is None or row[1] != 1:
                    raise ValueError('Missing or unsupported clinic state')
                self.before = row[0]
                _load(self.agenda, self.before)
                self.failed = False
            self.depth += 1
            return self
        except BaseException:
            if self.depth == 0 and hasattr(self, 'db'):
                self.db.close()
            self.mutex.release()
            raise

    def __exit__(self, exc_type, exc, tb):
        self.failed = self.failed or exc_type is not None
        self.depth -= 1
        try:
            if self.depth == 0:
                try:
                    if self.failed:
                        self.db.rollback()
                        _load(self.agenda, self.before)
                        if exc_type is None:
                            raise RuntimeError('Nested transaction failed; changes rolled back')
                    else:
                        payload = _dump(self.agenda)
                        self.db.execute('UPDATE agenda_state SET payload=? WHERE clinic_id=?',
                                        (payload, self.clinic_id))
                        self.db.commit()
                except BaseException:
                    self.db.rollback()
                    _load(self.agenda, self.before)
                    raise
                finally:
                    self.db.close()
        finally:
            self.mutex.release()
        return False


class DurableAgenda(workflow.SimulatedAgenda):
    """Reuse the tested in-memory engine, serialized across processes by SQLite.

    A confirmation is a durable LOCAL pilot booking, never a Google confirmation.
    Clinic identity is supplied by trusted server configuration, not a client form.
    """
    @classmethod
    def create(cls, path, clinic_id, initial):
        if not isinstance(clinic_id, str) or not clinic_id.strip():
            raise ValueError('Clinic required')
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.touch(mode=0o600, exist_ok=True)
        if os.name == 'posix':
            os.chmod(path, 0o600)
        # Never reset an existing clinic on restart or deploy.
        db = sqlite3.connect(path, timeout=15)
        try:
            db.execute('PRAGMA journal_mode=WAL')
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS agenda_state ('
                           'clinic_id TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)')
                db.execute('INSERT OR IGNORE INTO agenda_state VALUES (?,1,?)',
                           (clinic_id, _dump(initial)))
        finally:
            db.close()
        return cls.open(path, clinic_id)

    @classmethod
    def open(cls, path, clinic_id):
        path = Path(path).resolve()
        if not path.is_file():
            raise FileNotFoundError('Scheduling database not found')
        instance = cls.__new__(cls)
        instance.lock = _TransactionLock(instance, str(path), clinic_id)
        with instance.lock:
            pass
        return instance

    def backup(self, destination):
        """Consistent SQLite backup, including all clinics. Keep access private."""
        target = Path(destination).resolve()
        if target.exists():
            raise FileExistsError('Refusing to overwrite a backup')
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.touch(mode=0o600, exist_ok=False)
        source = sqlite3.connect(self.lock.path)
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Invalid backup')
        finally:
            dest.close()
            source.close()
        return target
