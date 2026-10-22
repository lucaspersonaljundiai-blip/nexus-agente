"""Histórico cronológico de agendamentos e contexto de atendimento do NEXUS.

DEMONSTRAÇÃO OFFLINE, somente dados fictícios. Motivos e exames são dados
potencialmente sensíveis: armazenamento sem criptografia, não pronto para produção.
Jamais exportar contexto clínico para Google Agenda, painel financeiro ou logs.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

UTC = timezone.utc
ROLES = frozenset({'scheduler', 'clinician', 'clinic_admin'})
KINDS = frozenset({'primeira_consulta', 'retorno', 'avaliacao', 'procedimento', 'outro'})
PAYMENT_MODES = frozenset({'particular', 'convenio', 'misto'})
CONTEXT_KINDS = frozenset({'motivo_informado', 'exames_previstos', 'exames_trazidos', 'observacao_retorno', 'nota_prontuario'})
STATUSES = frozenset({'agendada', 'realizada', 'cancelada', 'falta'})
ID_RE = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$')


@dataclass(frozen=True)
class HistoryPrincipal:
    """Identidade validada pela camada de autenticação, nunca pelo navegador."""
    clinic_id: str
    role: str

    def __post_init__(self):
        _id(self.clinic_id)
        if self.role not in ROLES:
            raise PermissionError('Papel não autorizado')


class HistoryConflict(ValueError):
    pass


def _id(value: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError('Identificador inválido')
    return value


def _stamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Data e hora com fuso são obrigatórias')
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def _text(value: str | None, size: int = 400) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > size:
        raise ValueError('Texto inválido ou excessivamente longo')
    return value.strip() or None


def _hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                  separators=(',', ':')).encode('utf-8')).hexdigest()


class PatientHistoryStore:
    """Demonstração SQLite, isolada POR clínica e não conectada ao painel financeiro."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        if os.name == 'posix':
            os.chmod(self.path, 0o600)
        with self._db() as db:
            db.executescript('''
             CREATE TABLE IF NOT EXISTS patient_appointments (
               clinic_id TEXT NOT NULL, patient_ref TEXT NOT NULL,
               appointment_ref TEXT NOT NULL, professional_ref TEXT NOT NULL,
               specialty TEXT NOT NULL, visit_kind TEXT NOT NULL,
               payment_mode TEXT NOT NULL, insurer TEXT, insurance_plan TEXT,
               starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
               status TEXT NOT NULL, return_of_ref TEXT, created_at TEXT NOT NULL,
               PRIMARY KEY(clinic_id,appointment_ref)
             );
             CREATE INDEX IF NOT EXISTS ix_patient_timeline
               ON patient_appointments(clinic_id,patient_ref,starts_at);
             CREATE TABLE IF NOT EXISTS appointment_events (
               clinic_id TEXT NOT NULL, event_ref TEXT NOT NULL,
               appointment_ref TEXT NOT NULL, patient_ref TEXT NOT NULL,
               occurred_at TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
               details TEXT NOT NULL, fingerprint TEXT NOT NULL,
               PRIMARY KEY(clinic_id,event_ref),
               FOREIGN KEY(clinic_id,appointment_ref) REFERENCES patient_appointments(clinic_id,appointment_ref)
             );
             CREATE INDEX IF NOT EXISTS ix_patient_events
               ON appointment_events(clinic_id,patient_ref,occurred_at);
             CREATE TABLE IF NOT EXISTS clinical_context (
               clinic_id TEXT NOT NULL, entry_ref TEXT NOT NULL,
               appointment_ref TEXT NOT NULL, patient_ref TEXT NOT NULL,
               occurred_at TEXT NOT NULL, kind TEXT NOT NULL,
               content TEXT NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL,
               PRIMARY KEY(clinic_id,entry_ref),
               FOREIGN KEY(clinic_id,appointment_ref) REFERENCES patient_appointments(clinic_id,appointment_ref)
             );
             CREATE INDEX IF NOT EXISTS ix_clinical_context
               ON clinical_context(clinic_id,patient_ref,occurred_at);
            ''')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA busy_timeout=10000')
            with db:
                yield db
        finally:
            db.close()

    def _appointment(self, db, p: HistoryPrincipal, appointment_ref: str):
        row = db.execute('SELECT * FROM patient_appointments WHERE clinic_id=? AND appointment_ref=?',
                         (p.clinic_id,_id(appointment_ref))).fetchone()
        if row is None:
            raise LookupError('Atendimento não encontrado nesta clínica')
        return row

    def _event(self, db, p: HistoryPrincipal, event_ref: str, fingerprint: str):
        row = db.execute('SELECT fingerprint FROM appointment_events WHERE clinic_id=? AND event_ref=?',
                         (p.clinic_id,event_ref)).fetchone()
        if row is not None:
            if row['fingerprint'] != fingerprint:
                raise HistoryConflict('Evento repetido com conteúdo divergente')
            return True
        return False

    def _append_event(self, db, p, *, event_ref, appointment_ref, patient_ref, occurred_at, kind, actor, details, fingerprint):
        db.execute('''INSERT INTO appointment_events
           (clinic_id,event_ref,appointment_ref,patient_ref,occurred_at,kind,actor,details,fingerprint)
           VALUES (?,?,?,?,?,?,?,?,?)''',
           (p.clinic_id,event_ref,appointment_ref,patient_ref,occurred_at,kind,actor,
            json.dumps(details,ensure_ascii=False,sort_keys=True),fingerprint))

    def book(self, p: HistoryPrincipal, *, event_ref: str, appointment_ref: str,
             patient_ref: str, professional_ref: str, specialty: str,
             visit_kind: str, payment_mode: str, starts_at: datetime,
             ends_at: datetime, occurred_at: datetime,
             insurer: str | None = None, insurance_plan: str | None = None,
             return_of_ref: str | None = None, actor: str = 'paciente') -> bool:
        if p.role not in ('scheduler','clinic_admin','clinician'):
            raise PermissionError('Sem autorização para agendar')
        for v in (event_ref,appointment_ref,patient_ref,professional_ref,specialty): _id(v)
        if return_of_ref is not None: _id(return_of_ref)
        if visit_kind not in KINDS or payment_mode not in PAYMENT_MODES:
            raise ValueError('Tipo de consulta ou pagamento inválido')
        insurer = _text(insurer,120)
        insurance_plan = _text(insurance_plan,120)
        if payment_mode in ('convenio','misto') and not insurer:
            raise ValueError('Informe o convênio utilizado')
        if payment_mode == 'particular' and (insurer or insurance_plan):
            raise ValueError('Consulta particular não exige convênio')
        start,end,when=map(_stamp,(starts_at,ends_at,occurred_at))
        if start >= end: raise ValueError('Intervalo inválido')
        payload=dict(appointment_ref=appointment_ref,patient_ref=patient_ref,
             professional_ref=professional_ref,specialty=specialty,visit_kind=visit_kind,
             payment_mode=payment_mode,insurer=insurer,insurance_plan=insurance_plan,
             starts_at=start,ends_at=end,return_of_ref=return_of_ref,
             occurred_at=when,actor=actor,kind='agendamento')
        fingerprint = _hash(payload)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._event(db,p,event_ref,fingerprint): return False
            existing=db.execute('SELECT 1 FROM patient_appointments WHERE clinic_id=? AND appointment_ref=?',
                                (p.clinic_id,appointment_ref)).fetchone()
            if existing: raise HistoryConflict('Atendimento já cadastrado')
            if return_of_ref:
                prior=self._appointment(db,p,return_of_ref)
                if prior['patient_ref'] != patient_ref or return_of_ref == appointment_ref:
                    raise ValueError('Retorno precisa referenciar consulta anterior do mesmo paciente')
            db.execute('''INSERT INTO patient_appointments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
               (p.clinic_id,patient_ref,appointment_ref,professional_ref,specialty,visit_kind,
                payment_mode,insurer,insurance_plan,start,end,'agendada',return_of_ref,when))
            self._append_event(db,p,event_ref=event_ref,appointment_ref=appointment_ref,
                patient_ref=patient_ref,occurred_at=when,kind='agendamento',actor=actor,
                details={'starts_at':start,'ends_at':end,'visit_kind':visit_kind},fingerprint=fingerprint)
        return True

    def change(self, p: HistoryPrincipal, *, event_ref: str, appointment_ref: str,
               occurred_at: datetime, actor: str, action: str,
               starts_at: datetime | None = None, ends_at: datetime | None = None) -> bool:
        if p.role not in ('scheduler','clinic_admin','clinician'):
            raise PermissionError('Sem autorização para alterar consulta')
        _id(event_ref); _id(appointment_ref)
        if actor not in ('paciente','clinica','nexus'):
            raise ValueError('Origem inválida')
        if action not in ('remarcacao','cancelamento','realizacao','falta'):
            raise ValueError('Ação inválida')
        when=_stamp(occurred_at)
        if action == 'remarcacao':
            if starts_at is None or ends_at is None: raise ValueError('Datas de remarcação obrigatórias')
            start,end=_stamp(starts_at),_stamp(ends_at)
            if start >= end: raise ValueError('Intervalo inválido')
        else:
            if starts_at is not None or ends_at is not None:
                raise ValueError('Datas só podem ser informadas na remarcação')
            start=end=None
        payload=dict(appointment_ref=appointment_ref,occurred_at=when,actor=actor,
                     action=action,starts_at=start,ends_at=end)
        digest=_hash(payload)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._event(db,p,event_ref,digest): return False
            old=self._appointment(db,p,appointment_ref)
            if old['status'] != 'agendada':
                raise HistoryConflict('Somente consultas agendadas podem ser alteradas')
            details={}
            if action=='remarcacao':
                if start==old['starts_at'] and end==old['ends_at']:
                    raise HistoryConflict('Novo horário é igual ao atual')
                details={'antes':old['starts_at'],'depois':start}
                db.execute('''UPDATE patient_appointments SET starts_at=?,ends_at=?
                              WHERE clinic_id=? AND appointment_ref=?''',
                              (start,end,p.clinic_id,appointment_ref))
            else:
                final={'cancelamento':'cancelada','realizacao':'realizada','falta':'falta'}[action]
                db.execute('''UPDATE patient_appointments SET status=?
                              WHERE clinic_id=? AND appointment_ref=?''',
                              (final,p.clinic_id,appointment_ref))
                details={'status':final}
            self._append_event(db,p,event_ref=event_ref,appointment_ref=appointment_ref,
                 patient_ref=old['patient_ref'],occurred_at=when,kind=action,actor=actor,
                 details=details,fingerprint=digest)
        return True

    def record_context(self, p: HistoryPrincipal, *, entry_ref: str, appointment_ref: str,
                       occurred_at: datetime, kind: str, content: str,
                       source: str = 'paciente') -> bool:
        """Notas adicionadas sem sobrescrever outras; acesso ao conteúdo só para clínico.

        Recepção pode registrar informação espontânea do paciente, não validar exames.
        """
        _id(entry_ref); _id(appointment_ref)
        if kind not in CONTEXT_KINDS: raise ValueError('Tipo de informação inválido')
        if source not in ('paciente','profissional'):
            raise ValueError('Fonte inválida')
        if source == 'profissional' and p.role != 'clinician':
            raise PermissionError('Validação clínica exige profissional autorizado')
        # O prontuário pertence exclusivamente ao profissional clínico da
        # própria clínica. Recepção, pacientes e assistentes automáticos
        # não podem registrar nem ler esta categoria.
        if kind == 'nota_prontuario' and (p.role != 'clinician' or source != 'profissional'):
            raise PermissionError('Prontuário exclusivo do profissional autorizado')
        value=_text(content,500)
        if not value: raise ValueError('Informação não pode ser vazia')
        when=_stamp(occurred_at)
        data=dict(appointment_ref=appointment_ref,occurred_at=when,kind=kind,
                  content=value,source=source)
        digest=_hash(data)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._appointment(db,p,appointment_ref)
            old=db.execute('SELECT fingerprint FROM clinical_context WHERE clinic_id=? AND entry_ref=?',
                           (p.clinic_id,entry_ref)).fetchone()
            if old is not None:
                if old['fingerprint'] != digest:
                    raise HistoryConflict('Informação repetida com conteúdo diferente')
                return False
            db.execute('''INSERT INTO clinical_context VALUES (?,?,?,?,?,?,?,?,?)''',
               (p.clinic_id,entry_ref,appointment_ref,self._appointment(db,p,appointment_ref)['patient_ref'],
                when,kind,value,source,digest))
        return True

    def timeline(self, p: HistoryPrincipal, *, patient_ref: str) -> dict:
        """Recepção vê histórico administrativo; conteúdo sensível só para clinician."""
        _id(patient_ref)
        with self._db() as db:
            apps=[dict(r) for r in db.execute('''SELECT patient_ref,appointment_ref,professional_ref,
                specialty,visit_kind,payment_mode,insurer,insurance_plan,
                starts_at,ends_at,status,return_of_ref FROM patient_appointments
                WHERE clinic_id=? AND patient_ref=? ORDER BY starts_at,appointment_ref''',
                (p.clinic_id,patient_ref))]
            events=[dict(r) for r in db.execute('''SELECT appointment_ref,occurred_at,kind,actor,details
                FROM appointment_events WHERE clinic_id=? AND patient_ref=?
                ORDER BY occurred_at,event_ref''',(p.clinic_id,patient_ref))]
            for event in events: event['details']=json.loads(event['details'])
            notes=[]
            if p.role == 'clinician':
                notes=[dict(r) for r in db.execute('''SELECT appointment_ref,occurred_at,
                    kind,content,source FROM clinical_context WHERE clinic_id=? AND patient_ref=?
                    ORDER BY occurred_at,entry_ref''',(p.clinic_id,patient_ref))]
        counters={
          'remarcacoes_solicitadas_paciente':sum(e['kind']=='remarcacao' and e['actor']=='paciente' for e in events),
          'cancelamentos_solicitados_paciente':sum(e['kind']=='cancelamento' and e['actor']=='paciente' for e in events),
          'cancelamentos_feitos_clinica':sum(e['kind']=='cancelamento' and e['actor']=='clinica' for e in events),
          'faltas_registradas':sum(e['kind']=='falta' for e in events),
          'consultas_realizadas':sum(a['status']=='realizada' for a in apps),
        }
        return {'clinic_id':p.clinic_id,'patient_ref':patient_ref,
                'appointments':apps,'events':events,'clinical_context':notes,
                'summary':counters,'clinical_content_visible':p.role=='clinician'}

    def briefing(self, p: HistoryPrincipal, *, appointment_ref: str) -> dict:
        """Briefing clínico mínimo: apenas profissional autorizado."""
        if p.role != 'clinician': raise PermissionError('Briefing clínico só para profissional autorizado')
        with self._db() as db:
            ap=dict(self._appointment(db,p,appointment_ref))
            notes=[dict(r) for r in db.execute('''SELECT occurred_at,kind,content,source
                FROM clinical_context WHERE clinic_id=? AND appointment_ref=?
                ORDER BY occurred_at,entry_ref''',(p.clinic_id,appointment_ref))]
            previous=None
            if ap['return_of_ref']:
                previous=dict(self._appointment(db,p,ap['return_of_ref']))
        return {'appointment_ref':appointment_ref,'patient_ref':ap['patient_ref'],
                'starts_at':ap['starts_at'],'visit_kind':ap['visit_kind'],
                'payment_mode':ap['payment_mode'],'insurer':ap['insurer'],
                'return_of_ref':ap['return_of_ref'],
                'previous_visit':({'appointment_ref':previous['appointment_ref'],
                   'starts_at':previous['starts_at'],'status':previous['status']} if previous else None),
                'context':notes,'notice':'Relatos informados; não são diagnóstico ou prontuário validado'}

    def scheduled_consultations(self, p: HistoryPrincipal) -> list[dict]:
        """Agenda clínica para o briefing local; não faz consulta global de pacientes.

        Exige profissional autorizado e filtra sempre pela clínica do principal.
        Em produção também será necessário filtrar pela identidade do médico.
        """
        if p.role != 'clinician':
            raise PermissionError('Agenda de briefing exclusiva de profissional autorizado')
        with self._db() as db:
            rows = db.execute('''SELECT appointment_ref,patient_ref,professional_ref,
                starts_at,visit_kind,status FROM patient_appointments
                WHERE clinic_id=? AND status='agendada'
                ORDER BY starts_at,appointment_ref''', (p.clinic_id,)).fetchall()
        return [dict(r) for r in rows]
