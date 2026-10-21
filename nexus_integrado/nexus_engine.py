"""NEXUS Dentario: prototipo offline de remarcacao em cascata.

Nao conectar a pacientes reais nem usar dados sensiveis. Requer Python >=3.10.
O codigo protege consistencia local por transacoes SQLite, mas nao e sistema de producao.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path


class ScheduleError(Exception):
    """Violacao de uma regra de agendamento."""


def dt(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ScheduleError(f"Data ISO invalida: {value!r}") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ScheduleError("Horarios devem ter fuso horario explicito, ex.: -03:00")
    return result


def intersects(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return dt(a_start) < dt(b_end) and dt(b_start) < dt(a_end)


class NexusMotor:
    def __init__(self, db_path: str | Path = ":memory:"):
        self.con = sqlite3.connect(str(db_path), isolation_level=None, timeout=10)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.execute("PRAGMA busy_timeout = 10000")
        self.con.execute("PRAGMA journal_mode = WAL")
        self._savepoint_counter = 0
        self.con.executescript("""
            CREATE TABLE IF NOT EXISTS patients (
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                accepts_early INTEGER NOT NULL DEFAULT 0 CHECK(accepts_early IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS providers (
                id TEXT PRIMARY KEY, procedures TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS slots (
                id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES providers(id),
                start_at TEXT NOT NULL, end_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL REFERENCES patients(id),
                slot_id TEXT NOT NULL REFERENCES slots(id),
                procedure TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('scheduled','completed','canceled','moved','no_show')),
                source TEXT NOT NULL CHECK(source IN ('original','waitlist','early')),
                origin_id INTEGER REFERENCES appointments(id)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot ON appointments(slot_id)
                WHERE status IN ('scheduled','completed');
            CREATE TABLE IF NOT EXISTS waitlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL REFERENCES patients(id),
                procedure TEXT NOT NULL, windows TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('active','booked')),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot_id TEXT NOT NULL REFERENCES slots(id),
                patient_id TEXT NOT NULL REFERENCES patients(id),
                procedure TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('early','waitlist')),
                original_appointment_id INTEGER REFERENCES appointments(id),
                waitlist_id INTEGER REFERENCES waitlist(id),
                status TEXT NOT NULL CHECK(status IN ('pending','accepted','declined','expired')),
                created_at TEXT NOT NULL, expires_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_offer_per_slot ON offers(slot_id)
                WHERE status='pending';
        """)

    @contextmanager
    def tx(self):
        """Transacoes atomicas com SAVEPOINT em operacoes locais encadeadas."""
        if self.con.in_transaction:
            self._savepoint_counter += 1
            marker = f"nexus_sp_{self._savepoint_counter}"
            self.con.execute(f"SAVEPOINT {marker}")
            try:
                yield
            except Exception:
                self.con.execute(f"ROLLBACK TO SAVEPOINT {marker}")
                self.con.execute(f"RELEASE SAVEPOINT {marker}")
                raise
            else:
                self.con.execute(f"RELEASE SAVEPOINT {marker}")
        else:
            self.con.execute("BEGIN IMMEDIATE")
            try:
                yield
            except Exception:
                self.con.execute("ROLLBACK")
                raise
            else:
                self.con.execute("COMMIT")

    def register_patient(self, id: str, name: str, accepts_early: bool = False):
        with self.tx():
            self.con.execute("INSERT INTO patients VALUES (?,?,?)", (id, name, int(accepts_early)))

    def register_provider(self, id: str, procedures: dict[str, int]):
        if not procedures or any(not p or minutes <= 0 for p, minutes in procedures.items()):
            raise ScheduleError("Procedimentos devem ter duracao positiva em minutos")
        with self.tx():
            self.con.execute("INSERT INTO providers VALUES (?,?)", (id, json.dumps(procedures)))

    def add_slot(self, id: str, provider_id: str, start_at: str, end_at: str):
        if dt(start_at) >= dt(end_at):
            raise ScheduleError("Inicio deve ser anterior ao fim")
        with self.tx():
            slots = self.con.execute("SELECT * FROM slots WHERE provider_id=?", (provider_id,)).fetchall()
            if any(intersects(start_at, end_at, s['start_at'], s['end_at']) for s in slots):
                raise ScheduleError("Horarios sobrepostos para o mesmo profissional")
            self.con.execute("INSERT INTO slots VALUES (?,?,?,?)", (id, provider_id, start_at, end_at))

    def _slot(self, slot_id):
        result = self.con.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
        if result is None:
            raise ScheduleError("Vaga inexistente")
        return result

    def _can_do(self, slot, procedure):
        provider = self.con.execute("SELECT procedures FROM providers WHERE id=?", (slot['provider_id'],)).fetchone()
        required = json.loads(provider['procedures']).get(procedure)
        return bool(required and (dt(slot['end_at'])-dt(slot['start_at'])).total_seconds() >= required*60)

    def _slot_free(self, slot_id):
        return not self.con.execute(
            "SELECT 1 FROM appointments WHERE slot_id=? AND status IN ('scheduled','completed')", (slot_id,)
        ).fetchone()

    def _patient_free(self, patient_id, slot, excluding_appointment_id=None):
        appointments = self.con.execute("""
            SELECT a.id, s.start_at, s.end_at FROM appointments a JOIN slots s ON s.id=a.slot_id
            WHERE a.patient_id=? AND a.status IN ('scheduled','completed')
        """, (patient_id,)).fetchall()
        return not any(
            a['id'] != excluding_appointment_id and
            intersects(slot['start_at'],slot['end_at'],a['start_at'],a['end_at'])
            for a in appointments
        )

    def add_appointment(self, patient_id, slot_id, procedure):
        with self.tx():
            slot = self._slot(slot_id)
            if not self._can_do(slot, procedure):
                raise ScheduleError("Procedimento incompativel com profissional ou duracao")
            if not self._slot_free(slot_id) or not self._patient_free(patient_id, slot):
                raise ScheduleError("Conflito de horario")
            return self.con.execute("""
                INSERT INTO appointments(patient_id,slot_id,procedure,status,source)
                VALUES (?,?,?,'scheduled','original')
            """, (patient_id, slot_id, procedure)).lastrowid

    def add_waitlist(self, patient_id, procedure, windows: list[tuple[str,str]], created_at: str):
        dt(created_at)
        if not windows or any(dt(a)>=dt(b) for a,b in windows):
            raise ScheduleError("A lista de espera requer janelas validas de disponibilidade")
        with self.tx():
            return self.con.execute("""
                INSERT INTO waitlist(patient_id,procedure,windows,status,created_at)
                VALUES (?,?,?,'active',?)
            """, (patient_id,procedure,json.dumps(windows),created_at)).lastrowid

    def cancel(self, appointment_id):
        with self.tx():
            a = self.con.execute("SELECT * FROM appointments WHERE id=?",(appointment_id,)).fetchone()
            if not a or a['status']!='scheduled':
                raise ScheduleError("Somente consulta agendada pode ser cancelada")
            self.con.execute("UPDATE appointments SET status='canceled' WHERE id=?", (appointment_id,))
            return a['slot_id']

    def _has_window(self, windows, slot):
        return any(dt(start)<=dt(slot['start_at']) and dt(end)>=dt(slot['end_at'])
                   for start,end in windows)

    def offer_next(self, slot_id, now, ttl_minutes=30):
        now_dt = dt(now)
        if ttl_minutes <= 0:
            raise ScheduleError("Validade da oferta invalida")
        with self.tx():
            slot=self._slot(slot_id)
            if dt(slot['start_at']) <= now_dt:
                return None
            self.con.execute("""
                UPDATE offers SET status='expired'
                WHERE slot_id=? AND status='pending' AND expires_at<=?
            """,(slot_id,now))
            pending=self.con.execute("SELECT id FROM offers WHERE slot_id=? AND status='pending'",(slot_id,)).fetchone()
            if pending or not self._slot_free(slot_id):
                return None
            attempts={r['patient_id'] for r in self.con.execute(
                "SELECT patient_id FROM offers WHERE slot_id=?",(slot_id,))}
            candidates=[]
            # Primeiro, antecipacoes autorizadas: a vaga futura volta a ser oferecida.
            booked=self.con.execute("""
                SELECT a.*, s.start_at AS orig_start FROM appointments a
                JOIN patients p ON p.id=a.patient_id JOIN slots s ON s.id=a.slot_id
                WHERE a.status='scheduled' AND p.accepts_early=1
                ORDER BY s.start_at,a.id
            """).fetchall()
            for a in booked:
                if (a['patient_id'] not in attempts and a['slot_id'] != slot_id and
                    dt(a['orig_start'])>dt(slot['start_at']) and
                    self._can_do(slot,a['procedure']) and
                    self._patient_free(a['patient_id'],slot,a['id'])):
                    candidates.append(("early",a['patient_id'],a['procedure'],a['id'],None))
            waiting=self.con.execute("SELECT * FROM waitlist WHERE status='active' ORDER BY created_at,id").fetchall()
            for w in waiting:
                if (w['patient_id'] not in attempts and self._can_do(slot,w['procedure']) and
                    self._has_window(json.loads(w['windows']),slot) and
                    self._patient_free(w['patient_id'],slot)):
                    candidates.append(("waitlist",w['patient_id'],w['procedure'],None,w['id']))
            if not candidates:
                return None
            kind,patient_id,procedure,original_id,waitlist_id=candidates[0]
            expiry=(now_dt+timedelta(minutes=ttl_minutes)).isoformat()
            id=self.con.execute("""
                INSERT INTO offers(slot_id,patient_id,procedure,kind,original_appointment_id,
                                   waitlist_id,status,created_at,expires_at)
                VALUES (?,?,?,?,?,?,'pending',?,?)
            """,(slot_id,patient_id,procedure,kind,original_id,waitlist_id,now,expiry)).lastrowid
            return {"offer_id":id,"patient_id":patient_id,"slot_id":slot_id,
                    "kind":kind,"expires_at":expiry}

    def answer_offer(self, offer_id, accept: bool, now: str):
        now_dt=dt(now)
        with self.tx():
            offer=self.con.execute("SELECT * FROM offers WHERE id=?",(offer_id,)).fetchone()
            if not offer or offer['status']!='pending':
                raise ScheduleError("Oferta inexistente ou ja encerrada")
            if now_dt>=dt(offer['expires_at']):
                self.con.execute("UPDATE offers SET status='expired' WHERE id=?",(offer_id,))
                return {"status":"expired"}
            if not accept:
                self.con.execute("UPDATE offers SET status='declined' WHERE id=?",(offer_id,))
                return {"status":"declined"}
            slot=self._slot(offer['slot_id'])
            if dt(slot['start_at'])<=now_dt or not self._slot_free(offer['slot_id']) or not self._can_do(slot,offer['procedure']):
                raise ScheduleError("Vaga indisponivel; nenhuma alteracao feita")
            freed=None
            if offer['kind']=='early':
                previous=self.con.execute("SELECT * FROM appointments WHERE id=?",(offer['original_appointment_id'],)).fetchone()
                if not previous or previous['status']!='scheduled' or previous['patient_id']!=offer['patient_id']:
                    raise ScheduleError("Agendamento de origem alterado")
                if not self._patient_free(offer['patient_id'],slot,previous['id']):
                    raise ScheduleError("Paciente tem conflito de horario")
                freed=previous['slot_id']
                self.con.execute("UPDATE appointments SET status='moved' WHERE id=?",(previous['id'],))
            else:
                wait=self.con.execute("SELECT * FROM waitlist WHERE id=?",(offer['waitlist_id'],)).fetchone()
                if not wait or wait['status']!='active' or not self._has_window(json.loads(wait['windows']),slot):
                    raise ScheduleError("Espera indisponivel ou disponibilidade alterada")
                if not self._patient_free(offer['patient_id'],slot):
                    raise ScheduleError("Paciente tem conflito de horario")
                self.con.execute("UPDATE waitlist SET status='booked' WHERE id=?",(offer['waitlist_id'],))
            appt=self.con.execute("""
                INSERT INTO appointments(patient_id,slot_id,procedure,status,source,origin_id)
                VALUES (?,?,?,'scheduled',?,?)
            """, (offer['patient_id'],offer['slot_id'],offer['procedure'],offer['kind'],offer['original_appointment_id'])).lastrowid
            self.con.execute("UPDATE offers SET status='accepted' WHERE id=?",(offer_id,))
            return {"status":"accepted","appointment_id":appt,"freed_slot_id":freed}

    def finish(self, appointment_id, attended: bool):
        with self.tx():
            appt=self.con.execute("SELECT status FROM appointments WHERE id=?",(appointment_id,)).fetchone()
            if not appt or appt['status']!='scheduled':
                raise ScheduleError("Atendimento nao esta agendado")
            self.con.execute("UPDATE appointments SET status=? WHERE id=?",
                             ('completed' if attended else 'no_show',appointment_id))

    def report(self):
        stats={}
        for row in self.con.execute("SELECT source,status,COUNT(*) count FROM appointments GROUP BY source,status"):
            stats[f"{row['source']}_{row['status']}"]=row['count']
        stats['offers_pending']=self.con.execute("SELECT count(*) FROM offers WHERE status='pending'").fetchone()[0]
        stats['waitlist_active']=self.con.execute("SELECT count(*) FROM waitlist WHERE status='active'").fetchone()[0]
        stats['concluded_from_waitlist']=stats.get('waitlist_completed',0)
        stats['concluded_after_early_move']=stats.get('early_completed',0)
        stats['causal_extra_appointments']='NAO_MEDIDO: exige contrafactual/baseline'
        return stats

    def appointments(self):
        return [dict(row) for row in self.con.execute("""
            SELECT a.*, p.name, s.start_at,s.end_at FROM appointments a
            JOIN patients p ON p.id=a.patient_id JOIN slots s ON s.id=a.slot_id
            ORDER BY s.start_at,a.id
        """)]

    def close(self):
        self.con.close()
