"""Default-off signed report ingest with explicit persisted titular attestation.

No enrollment/provisioning endpoint. Trusted provisioning must verify evidence;
DB flags do not turn a self-declared identity into a verified patient. Ingest
uses the existing provider connection, event table and transaction, never sends.
"""
import json,re,hashlib
from . import patient_history_report_pg as report
from .integration_envelope import inspect_signed_webhook,_reject_duplicate_json_fields
from .family_pilot_pg import _digest
from .family_pilot_window import phase
from .google_create_origin_release import SHARED_OCCUPANCY_LOCK_SQL,occupancy_lock_key
from .scoped_history_read import _id

class PersistedPatientIdentityPG:
    def resolve_in_transaction(self,cur,binding,*,purpose,field):
        b=binding
        if type(b) is not report.ReportBinding or purpose!=report.PURPOSE or field not in report.FIELDS:raise report.ReportUnavailable()
        cur.execute('''SELECT t.fields,t.identity_ref,t.evidence_digest,t.verifier_ref,t.verification_method,t.consent_ref,t.revision,t.valid_until,
            t.titular_verified,t.authorized,t.consent_confirmed,p.verified,c.consent_confirmed,t.valid_from<=CLOCK_TIMESTAMP(),t.valid_until>CLOCK_TIMESTAMP()
            FROM nexus_history_titular_v1 t JOIN nexus_history_patients_v1 p ON p.clinic_id=t.clinic_id AND p.patient_ref=t.patient_ref AND p.contact_digest=t.contact_digest
            JOIN nexus_family_pilot_contacts c ON c.clinic_id=t.clinic_id AND c.contact_digest=t.contact_digest
            WHERE t.clinic_id=%s AND t.professional_id=%s AND t.patient_ref=%s AND t.contact_digest=%s AND t.appointment_ref=%s AND t.purpose=%s
            FOR SHARE OF t,p,c''',(b.clinic,b.professional,b.patient_ref,b.contact_digest,b.appointment_ref,purpose))
        row=cur.fetchone()
        if (not row or len(row)!=15 or not all(v is True for v in row[8:])
                or not _id(row[1]) or not _id(row[3]) or not _id(row[5])
                or type(row[2]) is not str or re.fullmatch('[0-9a-f]{64}',row[2]) is None
                or row[4]!='reviewed_external_identity' or field not in row[0]):raise report.ReportUnavailable()
        # Bind provenance to attestation issuer/evidence too, not contact alone.
        identity=hashlib.sha256(json.dumps([row[1],row[2],row[3],row[4]],separators=(',',':')).encode()).hexdigest()
        return report.PatientReportAuthority(b,purpose,frozenset(row[0]),identity,row[5],row[6],row[7],True,True,True)

def is_report(raw):
    """Routing only, never authentication. Invalid envelopes use normal rejection."""
    try:
        if type(raw) is not bytes or len(raw)>256000:return False
        data=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields)
        messages=data['entry'][0]['changes'][0]['value']['messages']
        return any(type(m.get('text',{}).get('body')) is str and m['text']['body'].startswith('RELATO ') for m in messages)
    except Exception:return False

class PatientHistoryIngestPG:
    def __init__(self,*,provider,clinic,professional,still_active,enabled=False):
        if not _id(clinic) or not _id(professional) or not callable(still_active) or type(enabled) is not bool:raise ValueError('Protected history scope required')
        self.provider=provider;self.clinic=clinic;self.professional=professional;self.active=still_active;self.enabled=enabled
        self.identity=PersistedPatientIdentityPG()
    def ingest(self,raw,*,signature,app_secret,clinic_id,digest_key,test_phone_number_id,**unused):
        if not self.enabled or self.active() is not True or clinic_id!=self.clinic:raise report.ReportUnavailable()
        inspected=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids={self.clinic:test_phone_number_id})
        if inspected['item_count']!=1:raise report.ReportUnavailable()
        data=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields)
        if len(data['entry'])!=1 or len(data['entry'][0]['changes'])!=1:raise report.ReportUnavailable()
        value=data['entry'][0]['changes'][0]['value'];messages=value.get('messages',[])
        if len(messages)!=1 or value.get('statuses'):raise report.ReportUnavailable()
        message=messages[0];body=message.get('text',{}).get('body','')
        if type(body) is not str or len(body)>550 or not body.startswith('RELATO '):raise report.ReportUnavailable()
        field=body[7:].split(': ',1)[0]
        if field not in report.FIELDS:raise report.ReportUnavailable()
        sender=message.get('from');provider_id=message.get('id')
        if (type(sender) is not str or re.fullmatch('[0-9]{10,15}',sender) is None
                or type(provider_id) is not str or re.fullmatch(r'[A-Za-z0-9._:+/=-]{5,240}',provider_id) is None
                or type(digest_key) is not bytes or len(digest_key)<32):raise report.ReportUnavailable()
        contact=_digest(digest_key,'family_contact',self.clinic,sender)
        event=_digest(digest_key,'family_pilot_event',self.clinic,'message',provider_id,'')
        with self.provider.connect() as conn,conn.cursor() as cur:
            if conn.autocommit is not False:raise report.ReportUnavailable()
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.clinic,self.professional),))
            config,_,_=self.provider._config(cur,self.clinic)
            if (config.clinic_id,config.practitioner.professional_id)!=(self.clinic,self.professional) or phase(cur,self.clinic,lock=True)!='open':raise report.ReportUnavailable()
            # Ambiguous active assignments require explicit future selection;
            # never guess patient/appointment from a phone or a family role.
            cur.execute('''SELECT patient_ref,appointment_ref FROM nexus_history_titular_v1
                WHERE clinic_id=%s AND professional_id=%s AND contact_digest=%s AND purpose=%s AND %s=ANY(fields)
                AND titular_verified=TRUE AND authorized=TRUE AND consent_confirmed=TRUE
                AND valid_from<=CLOCK_TIMESTAMP() AND valid_until>CLOCK_TIMESTAMP()
                ORDER BY patient_ref,appointment_ref LIMIT 2 FOR SHARE''',(self.clinic,self.professional,contact,report.PURPOSE,field))
            candidates=cur.fetchmany(2)
            if len(candidates)!=1:raise report.ReportUnavailable()
            binding=report.ReportBinding(self.clinic,self.professional,candidates[0][0],contact,candidates[0][1])
            self.identity.resolve_in_transaction(cur,binding,purpose=report.PURPOSE,field=field)
            cur.execute('SELECT reply_text,reply_payload,delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s FOR UPDATE',(self.clinic,event,contact))
            previous=cur.fetchone()
            if previous is not None:
                if previous!=('',None,'none'):raise report.ReportUnavailable()
                cur.execute('SELECT entry_ref FROM nexus_history_entries_v1 WHERE clinic_id=%s AND source_event_digest=%s',(self.clinic,event))
                if cur.fetchone() is None:raise report.ReportUnavailable()
            else:
                cur.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES(%s,%s,%s,'','none')",(self.clinic,event,contact))
            writer=report.PatientHistoryReportPG(binding=binding,identity=self.identity,enabled=True)
            staged=writer.stage_in_transaction(cur,raw=raw,signature=signature,app_secret=app_secret,phone_id=test_phone_number_id,digest_key=digest_key)
            if self.active() is not True:raise report.ReportUnavailable()
        # COMMIT acknowledged by connection context before webhook ACK.
        return dict(ack_authorized=True,new=staged.changed,sender=None,event_digest=event,reply=None,kind='message',receipt=None,_private_history_report=True)
