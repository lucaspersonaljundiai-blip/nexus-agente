"""Signed *mock* service-delivery gate -> billing ledger, with no real transport.

This boundary deliberately DOES NOT turn cascade offers or reminders into billable
service. It accepts an outbound reply registration from a *trusted simulated*
attendant, then validates a provider-style signed status. It is NOT an endpoint,
a Meta integration or proof of real patient care. Real deployments must replace
registration with independently authenticated provider sends and verify consent.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3

from .billing import BillingLedger, _id

_SIG = re.compile(r"sha256=([0-9a-f]{64})\Z")
_PHONE = re.compile(r"[0-9]{5,32}\Z")
_MAX_BYTES = 65536


class SimulatedServiceDelivery:
    """Clinic-scoped receipt adapter with immutable pseudonymous outbound binding."""

    def __init__(self, path: str | Path, clinic_id: str, *, phone_number_id: str,
                 app_secret: bytes, ledger: BillingLedger):
        _id(clinic_id)
        if not isinstance(phone_number_id, str) or not _PHONE.fullmatch(phone_number_id):
            raise ValueError("Canal inválido")
        if not isinstance(app_secret, bytes) or len(app_secret) < 32:
            raise ValueError("Assinatura simulada fraca")
        if not isinstance(ledger, BillingLedger):
            raise TypeError("Ledger obrigatório")
        self.clinic, self.phone, self.secret, self.ledger = clinic_id, phone_number_id, app_secret, ledger
        # All evidence lives on the same local database. No patient identifier is persisted.
        if Path(path).resolve() != ledger.path.resolve():
            raise ValueError("Registro e faturamento precisam do mesmo banco")
        with ledger._connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mock_service_outbound (
                clinic_id TEXT NOT NULL, message_id TEXT NOT NULL,
                patient_digest TEXT NOT NULL, channel_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('patient_service_reply','reminder','marketing','offer')),
                PRIMARY KEY(clinic_id,message_id))""")

    def register_mock_reply(self, *, message_id: str, patient_external_id: str,
                            kind: str = "patient_service_reply", consent: bool = False) -> dict:
        """Mock only. Caller must independently establish eligibility and consent."""
        _id(message_id)
        if kind not in {'patient_service_reply', 'reminder', 'marketing', 'offer'}:
            raise ValueError("Categoria desconhecida")
        if consent is not True:
            raise PermissionError("Atendimento sem autorização")
        digest = self.ledger._digest(self.clinic, patient_external_id)
        with self.ledger._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                old = db.execute('SELECT patient_digest,channel_id,kind FROM mock_service_outbound '
                                 'WHERE clinic_id=? AND message_id=?',(self.clinic,message_id)).fetchone()
                new=(digest,self.phone,kind)
                if old and old != new:
                    raise ValueError('Identificador de mensagem reutilizado com outro vínculo')
                if not old:
                    db.execute('INSERT INTO mock_service_outbound VALUES(?,?,?,?,?)',
                               (self.clinic,message_id,digest,self.phone,kind))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {'registered':not bool(old),'mock_only':True,'messages_sent':0}

    def signed_fixture(self, message_id: str, status: str, at: datetime) -> tuple[bytes,str]:
        if not isinstance(at,datetime) or at.tzinfo is None or at.utcoffset() is None:
            raise ValueError('Timestamp com fuso obrigatório')
        body=json.dumps({'type':'mock_status','phone_number_id':self.phone,
                         'message_id':message_id,'status':status,
                         'timestamp':int(at.timestamp())},
                        separators=(',',':'),sort_keys=True).encode('utf-8')
        return body,'sha256='+hmac.new(self.secret,body,hashlib.sha256).hexdigest()

    def receive_signed_fixture(self, raw: bytes, signature: str, *, now: datetime) -> dict:
        if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError('Data precisa de fuso')
        if not isinstance(raw,bytes) or not 0<len(raw)<=_MAX_BYTES:
            raise ValueError('Corpo inválido')
        if not isinstance(signature,str) or not _SIG.fullmatch(signature):
            raise PermissionError('Assinatura ausente ou inválida')
        expected=hmac.new(self.secret,raw,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature[7:],expected):
            raise PermissionError('Assinatura inválida')
        try:
            payload=json.loads(raw)
            if type(payload) is not dict or set(payload)!={'type','phone_number_id','message_id','status','timestamp'}:
                raise ValueError('Formato de callback inesperado')
            if payload['type']!='mock_status' or payload['phone_number_id']!=self.phone:
                raise PermissionError('Canal incorreto')
            message_id=_id(payload['message_id'])
            status=payload['status']
            ts=payload['timestamp']
            if type(ts) is not int or ts<=0:
                raise ValueError('Timestamp inválido')
            if ts>int(now.timestamp())+300 or ts<int(now.timestamp())-72*3600:
                raise ValueError('Status fora da janela de tolerância')
            if status not in {'sent','delivered','read','failed'}:
                raise ValueError('Estado desconhecido')
        except (TypeError,KeyError,AttributeError,UnicodeDecodeError,json.JSONDecodeError) as exc:
            raise ValueError('Payload inválido') from exc
        with self.ledger._connection() as db:
            bound=db.execute('SELECT patient_digest,kind FROM mock_service_outbound '
                             'WHERE clinic_id=? AND message_id=? AND channel_id=?',
                             (self.clinic,message_id,self.phone)).fetchone()
            if not bound:
                raise PermissionError('Mensagem desconhecida ou sem vínculo')
            prior=db.execute('SELECT patient_digest FROM service_deliveries '
                             'WHERE clinic_id=? AND message_id=?',
                             (self.clinic,message_id)).fetchone()
        if prior:
            if prior[0] != bound[0]:
                raise ValueError('Registro de entrega divergente')
            return {'counted':False,'reason':'already_recorded','simulation_only':True}
        if status not in {'delivered','read'} or bound[1]!='patient_service_reply':
            return {'counted':False,'reason':'not_eligible','simulation_only':True}
        # No public patient ID needed: the only digest accepted is one that the
        # ledger itself derived during immutable mock outbound registration.
        return self.ledger.record_verified_digest(clinic_id=self.clinic,
                patient_digest=bound[0],message_id=message_id,
                delivered_at=datetime.fromtimestamp(ts,timezone.utc))