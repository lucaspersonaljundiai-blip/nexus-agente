"""Default-off PostgreSQL history reader/menu. No connection, producer or grants.

Provisioning must attest patient identity and original report provenance; this
reader never infers those from briefing/contact role and never backfills reports.
"""
import hashlib,json,hmac
from . import scoped_history_read as contract
from .family_doctor_menu_pg import DoctorMenuBinding
from .family_pilot_buttons import build_slot_menu
from zoneinfo import ZoneInfo
from .google_create_origin_release import SHARED_OCCUPANCY_LOCK_SQL,occupancy_lock_key

UNAVAILABLE='Historico indisponivel: fonte ou autorizacao atual nao comprovada. Nenhum relato foi exibido. Envie MENU.'

class ScopedHistoryPG:
    def __init__(self,*,binding,still_active,enabled=False):
        if type(binding) is not DoctorMenuBinding or not callable(still_active) or type(enabled) is not bool:raise ValueError('Protected history binding required')
        self.binding=binding;self.active=still_active;self.enabled=enabled
    def _begin(self,cur):
        if not self.enabled or self.active() is not True or cur.connection.autocommit is not False:raise contract.HistoryUnavailable()
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.binding.clinic,self.binding.professional),))
    def now(self,cur):
        cur.execute('SELECT CLOCK_TIMESTAMP()');return cur.fetchone()[0]
    def available_in_transaction(self,cur):
        self._begin(cur)
        cur.execute("SELECT to_regclass('nexus_history_patients_v1'),to_regclass('nexus_history_access_v1'),to_regclass('nexus_history_appointments_v1'),to_regclass('nexus_history_entries_v1')")
        row=cur.fetchone();return bool(row and len(row)==4 and all(x is not None for x in row))
    def authorize(self,cur,request):
        self._begin(cur);s=request.scope;b=self.binding
        if (s.clinic,s.professional,s.doctor_contact,s.purpose)!=(b.clinic,b.professional,b.contact_digest,contract.PURPOSE):raise contract.HistoryUnavailable()
        cur.execute('''SELECT a.fields,a.assignment_ref,a.consent_ref,a.revision,a.valid_from,a.valid_until,
            a.authorized,a.consent_confirmed,p.verified,p.association_ref,d.role,d.consent_confirmed,c.consent_confirmed
            FROM nexus_history_access_v1 a
            JOIN nexus_history_patients_v1 p ON p.clinic_id=a.clinic_id AND p.patient_ref=a.patient_ref
            JOIN nexus_family_pilot_contacts d ON d.clinic_id=a.clinic_id AND d.contact_digest=a.doctor_digest
            JOIN nexus_family_pilot_contacts c ON c.clinic_id=p.clinic_id AND c.contact_digest=p.contact_digest
            WHERE a.clinic_id=%s AND a.professional_id=%s AND a.doctor_digest=%s AND a.patient_ref=%s AND a.purpose=%s
            FOR SHARE OF a,p,d,c''',(s.clinic,s.professional,s.doctor_contact,s.patient_ref,s.purpose))
        row=cur.fetchone()
        if (not row or row[8] is not True or not contract._id(row[9]) or row[10:13]!=('MEDICO',True,True)):raise contract.HistoryUnavailable()
        cur.execute('''SELECT h.appointment_ref FROM nexus_history_appointments_v1 h
            JOIN nexus_history_patients_v1 p ON p.clinic_id=h.clinic_id AND p.patient_ref=h.patient_ref
            JOIN morpheus_changes_v1.bookings b ON b.clinic=h.clinic_id AND b.booking=h.booking_id AND b.professional=h.professional_id
            JOIN nexus_family_calendar_writes j ON j.clinic_id=b.clinic AND j.booking_id=b.booking AND j.contact_digest=p.contact_digest
            WHERE h.clinic_id=%s AND h.professional_id=%s AND h.patient_ref=%s AND j.state='applied'
            ORDER BY h.appointment_ref LIMIT 1001 FOR SHARE OF h,p,b,j''',(s.clinic,s.professional,s.patient_ref))
        refs=cur.fetchmany(1001)
        grant=contract.HistoryAuthorization(s,frozenset(row[0]),frozenset(r[0] for r in refs),row[1],row[2],row[3],row[4],row[5],row[6],row[7])
        contract._grant(grant,request,self.now(cur));return grant
    def read_in_transaction(self,cur,request,authorization,*,limit):
        s=request.scope
        cur.execute('''SELECT e.clinic_id,e.professional_id,e.patient_ref,e.appointment_ref,e.entry_ref,e.field,e.content,e.source,e.occurred_at
            FROM nexus_history_entries_v1 e JOIN nexus_history_patients_v1 p ON p.clinic_id=e.clinic_id AND p.patient_ref=e.patient_ref
            JOIN nexus_family_pilot_contacts author ON author.clinic_id=e.clinic_id AND author.contact_digest=e.source_sender_digest
            WHERE e.clinic_id=%s AND e.professional_id=%s AND e.patient_ref=%s
              AND e.appointment_ref=ANY(%s::text[]) AND e.field=ANY(%s::text[]) AND e.provenance_verified=TRUE
              AND ((e.source='paciente' AND e.source_sender_digest=p.contact_digest)
                OR (e.source='profissional' AND author.role='MEDICO' AND e.source_sender_digest=%s))
            ORDER BY e.occurred_at,e.entry_ref LIMIT %s FOR SHARE OF e,p,author''',
            (s.clinic,s.professional,s.patient_ref,sorted(authorization.appointment_refs),sorted(request.fields),s.doctor_contact,limit))
        return tuple(contract.HistoryEntry(*row) for row in cur.fetchmany(limit))
    def _choices(self,cur):
        if not self.available_in_transaction(cur):raise contract.HistoryUnavailable()
        b=self.binding
        cur.execute('''SELECT a.patient_ref,a.fields,a.revision,a.assignment_ref,a.consent_ref,h.appointment_ref,b.starts
            FROM nexus_history_access_v1 a JOIN nexus_history_appointments_v1 h
              ON h.clinic_id=a.clinic_id AND h.professional_id=a.professional_id AND h.patient_ref=a.patient_ref
            JOIN morpheus_changes_v1.bookings b ON b.clinic=h.clinic_id AND b.booking=h.booking_id AND b.professional=h.professional_id
            WHERE a.clinic_id=%s AND a.professional_id=%s AND a.doctor_digest=%s AND a.purpose=%s
              AND a.authorized=TRUE AND a.consent_confirmed=TRUE AND a.valid_from<=CLOCK_TIMESTAMP() AND a.valid_until>CLOCK_TIMESTAMP()
            ORDER BY b.starts,h.appointment_ref LIMIT 6 FOR SHARE OF a,h,b''',(b.clinic,b.professional,b.contact_digest,contract.PURPOSE))
        rows=cur.fetchmany(6)
        if len(rows)>5:raise contract.HistoryUnavailable()
        result=[]
        for patient,fields,revision,assignment,consent,appointment,start in rows:
            request=contract.HistoryRequest(contract.HistoryScope(b.clinic,b.professional,b.contact_digest,patient),frozenset(fields),5)
            contract._request(request);grant=self.authorize(cur,request)
            if appointment not in grant.appointment_refs:raise contract.HistoryUnavailable()
            token=hashlib.sha256(json.dumps([patient,revision,assignment,consent,appointment,start.isoformat(),sorted(fields)],separators=(',',':')).encode()).hexdigest()
            result.append((token,start.astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m/%Y %H:%M'),request))
        return result
    def turn(self,cur,*,text,listing,code,reply_plan):
        # SAVEPOINT lets missing schema/storage errors return an honest reply
        # without committing partial history work or poisoning the outbox tx.
        cur.execute('SAVEPOINT nexus_history_read')
        try:
            choices=self._choices(cur)
            if listing:
                if not choices:body='Nenhum vinculo de historico autorizado disponivel. Envie MENU.'
                else:
                    body='Escolha a consulta (horario de Sao Paulo) para ler relatos historicos separados do briefing.'
                    reply_plan.update(build_slot_menu(body,tuple((code('history:'+t),label) for t,label,_ in choices)))
            else:
                selected=[r for t,_,r in choices if hmac.compare_digest(text,code('history:'+t))]
                if len(selected)!=1:raise contract.HistoryUnavailable()
                reader=contract.ScopedHistoryReader(authorize=self.authorize,source=self,clock=lambda:self.now(cur),enabled=self.enabled)
                view=reader.read_in_transaction(cur,selected[0])
                labels={'motivo_informado':'Motivo informado','exames_previstos':'Exames previstos','exames_trazidos':'Exames trazidos','observacao_retorno':'Observacao de retorno'}
                body=view.notice+'\n'+ ('\n'.join(f'{i.occurred_at.isoformat()} | Relato de {i.source} | {labels[i.field]}: '+ ' '.join(i.content.split()) for i in view.items) if view.items else 'Nenhum relato com proveniencia comprovada encontrado no escopo autorizado.')
                if len(body)>3500:raise contract.HistoryUnavailable()
            if self.active() is not True:raise contract.HistoryUnavailable()
            cur.execute('RELEASE SAVEPOINT nexus_history_read');return body
        except Exception:
            cur.execute('ROLLBACK TO SAVEPOINT nexus_history_read');cur.execute('RELEASE SAVEPOINT nexus_history_read')
            reply_plan.clear();return UNAVAILABLE
