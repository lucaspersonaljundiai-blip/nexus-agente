"""Default-off report staging, no implicit family-role permission.

Signed Meta sender proves a contact, NOT patient titularity. The default identity
adapter always denies. The mounted persisted adapter must attest the titular and
explicit write purpose/consent in the same locked transaction. No read grant is
reused as a write grant. Caller rolls back all stages on error and owns COMMIT.
"""
from dataclasses import dataclass
import hashlib,hmac,json,re
from .integration_envelope import inspect_signed_webhook,_reject_duplicate_json_fields
from .family_pilot_pg import _digest
from .google_create_origin_release import SHARED_OCCUPANCY_LOCK_SQL,occupancy_lock_key
from .scoped_history_read import FIELDS,_id,_aware

PURPOSE='patient_history_report'
class ReportUnavailable(PermissionError):pass

@dataclass(frozen=True,repr=False)
class ReportBinding:
    clinic: str
    professional: str
    patient_ref: str
    contact_digest: str
    appointment_ref: str

@dataclass(frozen=True,repr=False)
class PatientReportAuthority:
    binding: ReportBinding
    purpose: str
    fields: frozenset[str]
    identity_ref: str
    consent_ref: str
    revision: int
    valid_until: object
    titular_authenticated: bool=False
    authorized: bool=False
    consent_confirmed: bool=False

@dataclass(frozen=True)
class StagedReport:
    changed: bool
    # Provisional only: never a durable receipt or permission to send.

class UnavailablePatientIdentity:
    def resolve_in_transaction(self,*args,**kwargs):raise ReportUnavailable('Patient titularity unavailable')

class PatientHistoryReportPG:
    def __init__(self,*,binding,identity=None,enabled=False):
        if type(binding) is not ReportBinding or type(enabled) is not bool:raise ValueError('Protected report binding required')
        self.binding=binding;self.identity=identity if identity is not None else UnavailablePatientIdentity();self.enabled=enabled
    def _authorize(self,cur,field):
        b=self.binding
        proof=self.identity.resolve_in_transaction(cur,b,purpose=PURPOSE,field=field)
        cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
        if (type(proof) is not PatientReportAuthority or proof.binding!=b or proof.purpose!=PURPOSE
                or proof.titular_authenticated is not True or proof.authorized is not True or proof.consent_confirmed is not True
                or type(proof.fields) is not frozenset or not proof.fields<=FIELDS or field not in proof.fields
                or not _id(proof.identity_ref) or not _id(proof.consent_ref)
                or type(proof.revision) is not int or proof.revision<1
                or not _aware(now) or not _aware(proof.valid_until) or now>=proof.valid_until):raise ValueError()
        return proof
    def stage_in_transaction(self,cur,*,raw,signature,app_secret,phone_id,digest_key):
        try:
            if not self.enabled or cur.connection.autocommit is not False:raise ValueError()
            b=self.binding
            if (not all(_id(v) for v in (b.clinic,b.professional,b.patient_ref,b.appointment_ref))
                    or type(b.contact_digest) is not str or re.fullmatch('[0-9a-f]{64}',b.contact_digest) is None
                    or type(digest_key) is not bytes or len(digest_key)<32):raise ValueError()
            envelope=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids={b.clinic:phone_id})
            if envelope['clinic_id']!=b.clinic or envelope['item_count']!=1:raise ValueError()
            data=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields)
            if len(data['entry'])!=1 or len(data['entry'][0]['changes'])!=1:raise ValueError()
            value=data['entry'][0]['changes'][0]['value']
            if len(value.get('messages',[]))!=1 or value.get('statuses'):raise ValueError()
            msg=value['messages'][0]
            if msg.get('type')!='text' or type(msg.get('text')) is not dict or set(msg['text'])!={'body'}:raise ValueError()
            sender=msg.get('from');event_id=msg.get('id');body=msg['text']['body']
            if (type(sender) is not str or re.fullmatch('[0-9]{10,15}',sender) is None
                    or type(event_id) is not str or re.fullmatch(r'[A-Za-z0-9._:+/=-]{5,240}',event_id) is None
                    or type(body) is not str or len(body)>550):raise ValueError()
            match=re.fullmatch(r'RELATO (motivo_informado|exames_previstos|exames_trazidos|observacao_retorno): ([\s\S]+)',body)
            if not match:raise ValueError()
            field,content=match.groups()
            if not content.strip() or len(content)>500:raise ValueError()
            sender_digest=_digest(digest_key,'family_contact',b.clinic,sender)
            if not hmac.compare_digest(sender_digest,b.contact_digest):raise ValueError()
            event=_digest(digest_key,'family_pilot_event',b.clinic,'message',event_id,'')
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',):raise ValueError()
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(b.clinic,b.professional),))
            proof=self._authorize(cur,field)
            cur.execute('''SELECT p.verified,c.consent_confirmed,h.appointment_ref
                FROM nexus_history_patients_v1 p JOIN nexus_family_pilot_contacts c ON c.clinic_id=p.clinic_id AND c.contact_digest=p.contact_digest
                JOIN nexus_history_appointments_v1 h ON h.clinic_id=p.clinic_id AND h.patient_ref=p.patient_ref
                JOIN morpheus_changes_v1.bookings b ON b.clinic=h.clinic_id AND b.booking=h.booking_id AND b.professional=h.professional_id
                JOIN nexus_family_calendar_writes j ON j.clinic_id=b.clinic AND j.booking_id=b.booking AND j.contact_digest=p.contact_digest
                WHERE p.clinic_id=%s AND h.professional_id=%s AND p.patient_ref=%s AND p.contact_digest=%s AND h.appointment_ref=%s AND j.state='applied'
                FOR SHARE OF p,c,h,b,j''',(b.clinic,b.professional,b.patient_ref,b.contact_digest,b.appointment_ref))
            if cur.fetchone()!=(True,True,b.appointment_ref):raise ValueError()
            cur.execute('SELECT recorded_at FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s FOR SHARE',(b.clinic,event,sender_digest))
            row=cur.fetchone()
            if not row or not _aware(row[0]):raise ValueError()
            # This timestamp means receipt of the signed report, not consultation.
            received=row[0]
            material=json.dumps(['patient-report-v1',b.clinic,b.professional,b.patient_ref,b.appointment_ref,event,sender_digest,
                hashlib.sha256(raw).hexdigest(),field,content,proof.identity_ref,proof.consent_ref,proof.revision],ensure_ascii=True,separators=(',',':'))
            provenance=hmac.new(digest_key,material.encode(),hashlib.sha256).hexdigest()
            entry=_digest(digest_key,'patient_history_report',b.clinic,event)
            columns=('clinic_id','professional_id','patient_ref','appointment_ref','entry_ref','field','content','source','occurred_at','source_event_digest','source_sender_digest','provenance_ref','provenance_verified')
            expected=(b.clinic,b.professional,b.patient_ref,b.appointment_ref,entry,field,content,'paciente',received,event,sender_digest,provenance,True)
            cur.execute('INSERT INTO nexus_history_entries_v1 ('+','.join(columns)+') VALUES ('+','.join('%s' for _ in columns)+') ON CONFLICT (clinic_id,entry_ref) DO NOTHING RETURNING entry_ref',expected)
            changed=cur.fetchone() is not None
            cur.execute('SELECT '+','.join(columns)+' FROM nexus_history_entries_v1 WHERE clinic_id=%s AND entry_ref=%s FOR SHARE',(b.clinic,entry))
            if cur.fetchone()!=expected or self._authorize(cur,field)!=proof:raise ValueError()
            return StagedReport(changed)
        except Exception:raise ReportUnavailable('Report unavailable; roll back transaction') from None
