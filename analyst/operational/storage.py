"""Explicit persistent LOCAL SQLite adapter, not PostgreSQL or production LINK."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3

from link.worker_contract import ContractError, Lease
from link.terminal_result import encode_terminal, terminal_digest, decode_terminal

SCHEMA = '''
CREATE TABLE link_tasks(task_id TEXT PRIMARY KEY, agent_id TEXT NOT NULL,
 attempt INTEGER NOT NULL, lease_until INTEGER NOT NULL, state TEXT NOT NULL,
 last_timestamp INTEGER NOT NULL);
CREATE TABLE link_event_receipts(event_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
 task_id TEXT NOT NULL REFERENCES link_tasks(task_id), terminal_result TEXT,
 consumed_by TEXT);
CREATE TABLE command_binding(message_id TEXT PRIMARY KEY, raw TEXT NOT NULL,
 task_id TEXT UNIQUE NOT NULL REFERENCES link_tasks(task_id), result TEXT,
 analyst_ack TEXT);
CREATE TABLE external_delivery(source_key TEXT PRIMARY KEY,
 message_id TEXT NOT NULL REFERENCES command_binding(message_id),
 command_digest TEXT NOT NULL, body TEXT,
 state TEXT NOT NULL CHECK(state IN ('received','posting','confirmed')),
 comment_id INTEGER, started_at INTEGER NOT NULL);
PRAGMA user_version=2;
'''


def shape(db):
    return db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()


def initialize(path):
    # Explicit init only. O_EXCL prevents replacement of any existing file/link.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + '\nCOMMIT;')
    # Failed initialization is deliberately preserved, never deleted/recreated.


class Transaction:
    def __init__(self, db, store):
        self.db, self.store = db, store

    def receipt(self, event_id):
        row = self.db.execute('SELECT digest FROM link_event_receipts WHERE event_id=?', (event_id,)).fetchone()
        return row[0] if row else None

    def lease(self, task_id):
        row = self.db.execute('SELECT * FROM link_tasks WHERE task_id=?', (task_id,)).fetchone()
        return Lease(*row) if row else None

    def update(self, lease):
        changed = self.db.execute('''UPDATE link_tasks SET state=?,last_timestamp=?
          WHERE task_id=? AND agent_id=? AND attempt=? AND lease_until=?
          AND state IN ('claimed','running')''',
          (lease.status, lease.last_timestamp, lease.task_id, lease.agent_id,
           lease.attempt, lease.lease_until))
        if changed.rowcount != 1:
            raise ContractError('local_lease_conflict')

    def record(self, event, lease):
        self.update(lease)
        self.db.execute('INSERT INTO link_event_receipts VALUES(?,?,?,NULL,NULL)',
                        (event.event_id, event.digest(), event.task_id))

    def terminal_receipt(self, event_id):
        row = self.db.execute('SELECT digest,terminal_result,task_id FROM link_event_receipts WHERE event_id=?', (event_id,)).fetchone()
        if row is None:
            return None
        event, _ = decode_terminal(row[1], row[0])
        if event.task_id != row[2] or event.event_id != event_id:
            raise ContractError('local_terminal_binding_mismatch')
        return tuple(row[:2])

    def record_terminal(self, event, lease, result):
        self.update(lease)
        raw = encode_terminal(event, result)
        self.db.execute('INSERT INTO link_event_receipts VALUES(?,?,?,?,NULL)',
                        (event.event_id, terminal_digest(raw), event.task_id, raw))
        if self.store.output is None:
            raise ContractError('missing_local_result')
        changed = self.db.execute('UPDATE command_binding SET result=? WHERE task_id=? AND result IS NULL',
                                  (self.store.output, event.task_id))
        if changed.rowcount != 1:
            raise ContractError('local_result_conflict')


class Store:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self.output = None
        with closing(sqlite3.connect(':memory:')) as expected, expected:
            expected.executescript(SCHEMA)
            self.expected = shape(expected)
        with self.connection(readonly=True):
            pass

    @contextmanager
    def connection(self, readonly=False):
        if self.path.is_symlink() or not self.path.is_file():
            raise ContractError('local_database_required')
        db = sqlite3.connect(self.path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'),
                             uri=True, timeout=5, isolation_level=None)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if db.execute('PRAGMA user_version').fetchone()[0] != 2 or shape(db) != self.expected:
                raise ContractError('incompatible_local_schema')
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield Transaction(db, self)
                db.commit()
            except BaseException:
                db.rollback()
                raise
