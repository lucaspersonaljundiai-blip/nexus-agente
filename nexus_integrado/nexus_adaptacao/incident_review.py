"""Quiet, durable incident triage for the fictitious LOCAL NEXUS pilot.

One review ticket per clinic *pause episode*. Only enumerated operational codes
are persisted; no free-form text, patient identifiers, contact details or PHI.
This module creates no notifications or network traffic. Production workers
must implement their own authenticated, idempotent notification delivery.
"""
from __future__ import annotations

from datetime import datetime

from .durable_agenda import DurableAgenda
from .rules import _ensure_aware

# These exact values are persisted. Changing them requires a data migration.
PRIORITIES = {
    'integrity_issue': 'critical',
    'provider_conflict': 'critical',
    'calendar_unavailable': 'high',
    'operator_review': 'normal',
    'manual_pause': 'low',
}
NEXT_ACTIONS = {
    'integrity_issue': 'inspect_local_integrity',
    'provider_conflict': 'reconcile_external_events',
    'calendar_unavailable': 'verify_fresh_complete_calendar_snapshot',
    'operator_review': 'review_operator_request',
    'manual_pause': 'review_manual_pause',
}
_ORDER = {'critical': 0, 'high': 1, 'normal': 2, 'low': 3}


class IncidentInbox:
    """Small clinic-scoped SQLite inbox; callers enforce user authorization."""

    def __init__(self, db_path: str, clinic_id: str):
        if not isinstance(clinic_id, str) or not clinic_id or len(clinic_id) > 128:
            raise ValueError('Invalid clinic')
        self.path = str(db_path)
        self.clinic = clinic_id

    def _open(self):
        return DurableAgenda.open(self.path, self.clinic)

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS incident_reviews (
            clinic_id TEXT NOT NULL,
            pause_sequence INTEGER NOT NULL CHECK(pause_sequence > 0),
            reason TEXT NOT NULL,
            priority TEXT NOT NULL CHECK(priority IN ('critical','high','normal','low')),
            opened_at TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('open','acknowledged','resolved')),
            acknowledged_at TEXT,
            resolved_at TEXT,
            PRIMARY KEY(clinic_id,pause_sequence)
        )''')
        db.execute('''CREATE TABLE IF NOT EXISTS incident_review_events (
            clinic_id TEXT NOT NULL, pause_sequence INTEGER NOT NULL,
            revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 3),
            action TEXT NOT NULL CHECK(action IN ('opened','acknowledged','resolved')),
            recorded_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,pause_sequence,revision),
            FOREIGN KEY(clinic_id,pause_sequence)
              REFERENCES incident_reviews(clinic_id,pause_sequence)
        )''')

    @classmethod
    def _opened(cls, db, clinic_id, pause_sequence, reason, opened_at):
        """Must be called under the SAME transaction as the safety pause."""
        cls._bootstrap(db)
        if reason not in PRIORITIES:
            raise ValueError('Unknown incident reason')
        result = db.execute('''INSERT OR IGNORE INTO incident_reviews
            (clinic_id,pause_sequence,reason,priority,opened_at,state)
            VALUES (?,?,?,?,?,'open')''',
            (clinic_id,pause_sequence,reason,PRIORITIES[reason],opened_at))
        if result.rowcount:
            db.execute('''INSERT INTO incident_review_events
                (clinic_id,pause_sequence,revision,action,recorded_at)
                VALUES (?,?,1,'opened',?)''', (clinic_id,pause_sequence,opened_at))

    @classmethod
    def _resolved(cls, db, clinic_id, pause_sequence, when):
        """Closing a pause closes its review ticket in the same transaction."""
        cls._bootstrap(db)
        row = db.execute('''SELECT state FROM incident_reviews
            WHERE clinic_id=? AND pause_sequence=?''',
            (clinic_id,pause_sequence)).fetchone()
        if row is None:
            raise RuntimeError('Missing review for operational pause')
        if row[0] == 'resolved':
            return
        db.execute('''UPDATE incident_reviews SET state='resolved', resolved_at=?
            WHERE clinic_id=? AND pause_sequence=?''', (when,clinic_id,pause_sequence))
        db.execute('''INSERT INTO incident_review_events
            (clinic_id,pause_sequence,revision,action,recorded_at)
            VALUES (?,?,3,'resolved',?)''', (clinic_id,pause_sequence,when))

    @classmethod
    def _restore_paused(cls, db, clinic_id):
        """Backfill pause rows from earlier 1125-test installations without tickets."""
        cls._bootstrap(db)
        has_safety = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operational_safety'").fetchone()
        if not has_safety:
            return
        existing = db.execute('''SELECT changes,reason,changed_at FROM operational_safety
            WHERE clinic_id=? AND state='paused' ''', (clinic_id,)).fetchone()
        if existing is not None:
            cls._opened(db,clinic_id,*existing)

    @staticmethod
    def _ticket(row):
        sequence,reason,priority,opened,state,ack,resolved = row
        return {
            'pause_sequence': sequence,
            'reason': reason,
            'priority': priority,
            'state': state,
            'opened_at': opened,
            'acknowledged_at': ack,
            'resolved_at': resolved,
            'next_action': NEXT_ACTIONS[reason],
            # No direct doctor/patient alerts; clinical staff should be
            # interrupted only via a separate explicitly approved policy.
            'doctor_notification_scheduled': False,
        }

    def list(self, *, include_resolved=False, limit=30) -> dict:
        if type(include_resolved) is not bool or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid incident filter')
        agenda = self._open()
        with agenda.lock:
            db = agenda.lock.db
            self._restore_paused(db,self.clinic)
            query = '''SELECT pause_sequence,reason,priority,opened_at,state,
                acknowledged_at,resolved_at FROM incident_reviews
                WHERE clinic_id=?'''
            args: list = [self.clinic]
            if not include_resolved:
                query += " AND state != 'resolved'"
            # Priority and sequence are deliberately deterministic; no patient data.
            query += ''' ORDER BY CASE priority WHEN 'critical' THEN 0
                WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,
                pause_sequence DESC LIMIT ?'''
            rows = db.execute(query,args+[limit]).fetchall()
            counts = db.execute('''SELECT priority, state, count(*) FROM incident_reviews
                WHERE clinic_id=? GROUP BY priority,state''', (self.clinic,)).fetchall()
            active = sum(count for priority,state,count in counts if state != 'resolved')
            urgent = sum(count for priority,state,count in counts
                         if state == 'open' and priority in ('critical','high'))
            return {
                'incidents': [self._ticket(row) for row in rows],
                'active_count': active,
                'unacknowledged_urgent_count': urgent,
                'admin_attention_required': urgent > 0,
                'doctor_notifications_sent': 0,
                'messages_sent': 0,
                'demo_only': True,
                'note': 'Operational codes only; Google state not verified',
            }

    def acknowledge(self, *, pause_sequence: int, now: datetime) -> dict:
        _ensure_aware(now)
        if type(pause_sequence) is not int or pause_sequence < 1:
            raise ValueError('Valid pause sequence required')
        agenda = self._open()
        with agenda.lock:
            db = agenda.lock.db
            self._restore_paused(db,self.clinic)
            active = db.execute('''SELECT changes FROM operational_safety
                WHERE clinic_id=? AND state='paused' ''', (self.clinic,)).fetchone()
            if active is None or active[0] != pause_sequence:
                raise LookupError('Incident is not the active operational pause')
            row = db.execute('''SELECT pause_sequence,reason,priority,opened_at,state,
                acknowledged_at,resolved_at FROM incident_reviews
                WHERE clinic_id=? AND pause_sequence=?''',
                (self.clinic,pause_sequence)).fetchone()
            if row is None or row[4]=='resolved':
                raise LookupError('Active incident not found')
            if row[4]=='open':
                stamp=now.isoformat()
                db.execute('''UPDATE incident_reviews SET state='acknowledged',
                    acknowledged_at=? WHERE clinic_id=? AND pause_sequence=?''',
                    (stamp,self.clinic,pause_sequence))
                db.execute('''INSERT INTO incident_review_events
                    (clinic_id,pause_sequence,revision,action,recorded_at)
                    VALUES (?,?,2,'acknowledged',?)''',
                    (self.clinic,pause_sequence,stamp))
                row=(row[0],row[1],row[2],row[3],'acknowledged',stamp,row[6])
            return self._ticket(row)

    def audit(self, *, pause_sequence: int) -> dict:
        if type(pause_sequence) is not int or pause_sequence < 1:
            raise ValueError('Valid pause sequence required')
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            self._restore_paused(db,self.clinic)
            rows=db.execute('''SELECT revision,action,recorded_at
                FROM incident_review_events WHERE clinic_id=? AND pause_sequence=?
                ORDER BY revision''', (self.clinic,pause_sequence)).fetchall()
            if not rows:
                raise LookupError('Incident not found')
            return {'events':[dict(revision=rev,action=action,recorded_at=stamp)
                              for rev,action,stamp in rows],
                    'demo_only':True,'messages_sent':0}
