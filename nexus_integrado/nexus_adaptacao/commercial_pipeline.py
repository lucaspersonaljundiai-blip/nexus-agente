"""Offline prospect CRM for the NEXUS commercial subordinate agent.

No browsing, automatic outreach, patient access, or personal contact capture.
Qualified opportunities and founder-partner selections are traceable and scoped.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime,timezone
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

_KINDS={'clinic','affiliate'}
_STAGES={'identified','qualified','contact_authorized','responded','meeting','interested',
         'selected','declined','do_not_contact'}
_URL_SCHEMES={'https','http'}
_TOKEN=re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$')


def _token(value):
    if not isinstance(value,str) or not _TOKEN.fullmatch(value): raise ValueError('Referência inválida')
    return value


def _domain(url):
    if not isinstance(url,str) or len(url)>1200: raise ValueError('URL inválida')
    p=urlsplit(url)
    if p.scheme not in _URL_SCHEMES or not p.hostname or p.username or p.password or p.port not in (None,80,443):
        raise ValueError('URL pública de organização inválida')
    host=p.hostname.lower().rstrip('.')
    if host.startswith('www.'): host=host[4:]
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]{2,250}',host) or '..' in host or '.' not in host:
        raise ValueError('Domínio inválido')
    if host.endswith(('.local','.test','.invalid','.internal')): raise ValueError('Domínio não público')
    return host


@dataclass(frozen=True)
class Prospect:
    lead_id:str
    kind:str
    organization:str
    website:str
    region:str
    evidence_url:str
    value_hypothesis:str
    evidence_date:str

    def __post_init__(self):
        _token(self.lead_id)
        if self.kind not in _KINDS: raise ValueError('Tipo inválido')
        for field,limit in [('organization',160),('region',100),('value_hypothesis',300)]:
            val=getattr(self,field)
            if not isinstance(val,str) or not val.strip() or len(val)>limit:
                raise ValueError('Dados de prospect incompletos')
        _domain(self.website)
        _domain(self.evidence_url)
        try: datetime.fromisoformat(self.evidence_date)
        except (TypeError,ValueError) as exc: raise ValueError('Data de evidência inválida') from exc


class ProspectStore:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self._db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS commercial_prospects (
                lead_id TEXT PRIMARY KEY, kind TEXT NOT NULL, organization TEXT NOT NULL,
                domain TEXT NOT NULL UNIQUE, website TEXT NOT NULL, region TEXT NOT NULL,
                evidence_url TEXT NOT NULL, evidence_date TEXT NOT NULL,
                value_hypothesis TEXT NOT NULL, stage TEXT NOT NULL,
                contact_authorized INTEGER NOT NULL DEFAULT 0, inserted_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS commercial_audit (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,lead_id TEXT NOT NULL,
                action TEXT NOT NULL, happened_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS founder_selections (
                lead_id TEXT PRIMARY KEY, selected_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_commercial_stage ON commercial_prospects(stage,kind);''')

    @contextmanager
    def _db(self):
        conn=sqlite3.connect(self.path,timeout=15,isolation_level=None)
        try:
            conn.execute('PRAGMA busy_timeout=15000')
            yield conn
        finally: conn.close()

    @staticmethod
    def _time(now):
        if now is None: now=datetime.now(timezone.utc)
        if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError('Data com fuso obrigatória')
        return now.isoformat()

    def add(self,prospect:Prospect,*,now=None):
        if not isinstance(prospect,Prospect): raise TypeError('Prospect obrigatório')
        timestamp=self._time(now)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                db.execute('INSERT INTO commercial_prospects VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                           (prospect.lead_id,prospect.kind,prospect.organization,
                            _domain(prospect.website),prospect.website,prospect.region,
                            prospect.evidence_url,prospect.evidence_date,prospect.value_hypothesis,
                            'identified',0,timestamp))
                db.execute('INSERT INTO commercial_audit(lead_id,action,happened_at) VALUES(?,?,?)',
                           (prospect.lead_id,'identified',timestamp))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {'lead_id':prospect.lead_id,'stage':'identified','messages_sent':0}

    def change_stage(self,lead_id:str,stage:str,*,contact_authorized:bool=False,now=None):
        _token(lead_id)
        if stage not in _STAGES or stage=='selected':
            raise ValueError('Seleção de fundador requer operação separada')
        timestamp=self._time(now)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                row=db.execute('SELECT stage,contact_authorized FROM commercial_prospects WHERE lead_id=?',
                               (lead_id,)).fetchone()
                if row is None: raise LookupError('Oportunidade não encontrada')
                old,authorized=row
                if old in ('selected','do_not_contact') and stage not in ('do_not_contact',):
                    raise PermissionError('Oportunidade bloqueada')
                if stage in {'contact_authorized','responded','meeting','interested'} and not (authorized or contact_authorized):
                    raise PermissionError('Contato deve ser expressamente autorizado')
                new_authorized=int(bool(authorized or contact_authorized))
                if stage=='do_not_contact': new_authorized=0
                db.execute('UPDATE commercial_prospects SET stage=?,contact_authorized=? WHERE lead_id=?',
                           (stage,new_authorized,lead_id))
                db.execute('INSERT INTO commercial_audit(lead_id,action,happened_at) VALUES(?,?,?)',
                           (lead_id,stage,timestamp))
                db.commit()
            except Exception:
                db.rollback(); raise
        return {'lead_id':lead_id,'stage':stage,'messages_sent':0}

    def select_founder(self,lead_id:str,*,now=None)->dict:
        """Atomic three-clinic maximum; selected is a pre-launch interest stage."""
        _token(lead_id)
        timestamp=self._time(now)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                row=db.execute('SELECT kind,stage,contact_authorized FROM commercial_prospects WHERE lead_id=?',
                               (lead_id,)).fetchone()
                if row is None: raise LookupError('Oportunidade não encontrada')
                if row[0]!='clinic' or not row[2] or row[1] not in {'interested','selected'}:
                    raise PermissionError('Fundador requer clínica interessada com contato autorizado')
                exists=db.execute('SELECT 1 FROM founder_selections WHERE lead_id=?',(lead_id,)).fetchone()
                if not exists:
                    count=db.execute('SELECT COUNT(*) FROM founder_selections').fetchone()[0]
                    if count>=3: raise ValueError('Três vagas de Parceiro Fundador já selecionadas')
                    db.execute('INSERT INTO founder_selections VALUES(?,?)',(lead_id,timestamp))
                    db.execute("UPDATE commercial_prospects SET stage='selected' WHERE lead_id=?",(lead_id,))
                    db.execute('INSERT INTO commercial_audit(lead_id,action,happened_at) VALUES(?,?,?)',
                               (lead_id,'selected',timestamp))
                db.commit()
            except Exception:
                db.rollback();raise
        return {'selected':True,'already_selected':bool(exists),'messages_sent':0,
                'payment_collected':False,'software_deployed':False}

    def release_founder(self,lead_id:str,*,now=None,do_not_contact:bool=False)->dict:
        """Explicit withdrawal frees a slot; never frees it on an accidental retry."""
        _token(lead_id)
        timestamp=self._time(now)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                present=db.execute('SELECT 1 FROM founder_selections WHERE lead_id=?',
                                   (lead_id,)).fetchone()
                if not present: raise LookupError('Nenhum vínculo fundador ativo')
                db.execute('DELETE FROM founder_selections WHERE lead_id=?',(lead_id,))
                stage='do_not_contact' if do_not_contact else 'declined'
                db.execute('UPDATE commercial_prospects SET stage=?,contact_authorized=? WHERE lead_id=?',
                           (stage,0 if do_not_contact else 1,lead_id))
                db.execute('INSERT INTO commercial_audit(lead_id,action,happened_at) VALUES (?,?,?)',
                           (lead_id,'founder_withdrawn',timestamp))
                db.commit()
            except Exception:
                db.rollback();raise
        return {'released':True,'slot_now_available':True,'messages_sent':0}

    def prioritized_queue(self,limit:int=20)->list[dict]:
        """Qualified institutional leads first; no unproven conversion predictions.

        Priority indicates workflow stage, *not* commercial viability or proof of
        need. Sites/organizations are not considered verified unless reviewed.
        """
        if type(limit) is not int or not 1<=limit<=100:
            raise ValueError('Tamanho de fila inválido')
        priorities={'interested':0,'meeting':1,'responded':2,'contact_authorized':3,
                    'qualified':4,'identified':5}
        with self._db() as db:
            rows=db.execute("SELECT lead_id,kind,organization,domain,stage,evidence_url,evidence_date "
                            "FROM commercial_prospects WHERE stage NOT IN "
                            "('selected','declined','do_not_contact')").fetchall()
        ranked=sorted(rows,key=lambda r:(priorities.get(r[4],9),0 if r[1]=='clinic' else 1,r[0]))
        return [{'lead_id':r[0],'kind':r[1],'organization':r[2],
                 'domain':r[3],'stage':r[4],
                 'evidence_url':r[5],'evidence_date':r[6],
                 'next_action':{
                    'identified':'verify_fit_from_public_sources',
                    'qualified':'prepare_non_sent_outreach_and_check_permission',
                    'contact_authorized':'personalized_contact_subject_to_channel_rules',
                    'responded':'offer_demo', 'meeting':'prepare_comparison',
                    'interested':'propose_founder_selection_if_clinic',
                 }.get(r[4],'review'),
                 'messages_sent':0} for r in ranked[:limit]]

    def summary(self)->dict:
        with self._db() as db:
            counts=dict(db.execute('SELECT stage,COUNT(*) FROM commercial_prospects GROUP BY stage'))
            founders=db.execute('SELECT COUNT(*) FROM founder_selections').fetchone()[0]
            affiliates=db.execute("SELECT COUNT(*) FROM commercial_prospects WHERE kind='affiliate'").fetchone()[0]
        return {'stages':counts,'founders_selected':founders,'founder_slots_remaining':3-founders,
                'affiliate_candidates':affiliates,'outbound_messages':0,'verified_revenue_brl':'0.00',
                'agent_running_autonomously':False}