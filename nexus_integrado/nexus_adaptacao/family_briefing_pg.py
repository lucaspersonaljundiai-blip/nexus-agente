"""Default-off preparation only, in the existing family events queue.

Protected host supplies clinic/doctor and current READ authority. No phone,
credentials, HTTP, extra queue, DDL or delivery authorization. Reserved payload
is intentionally NOT a Meta payload and is rejected by the existing sender.
"""
from contextlib import closing
from datetime import datetime,timedelta
import hashlib,json,re
from .briefing_contract import professional_briefing_text
from . import google_create_origin_release as origin
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction

KIND='nexus_briefing_prepared_v1'


def invalidate_in_transaction(cur,command):
    """Called with the change claim's SAME lock/cursor, before claim COMMIT."""
    i=command.intent
    cur.execute('''UPDATE nexus_family_pilot_events SET reply_text='',delivery_state='none'
        WHERE clinic_id=%s AND reply_payload->>'type'=%s
          AND reply_payload->>'booking'=%s AND reply_payload->>'professional'=%s
          AND delivery_state='queued' ''',(i.clinic_id,KIND,i.booking_id,i.professional_id))


class FamilyBriefingPG:
    def __init__(self,*,provider,clinic,doctor_digest,still_active,enabled=False,run_id=None):
        if (type(clinic) is not str or not clinic or type(doctor_digest) is not str
                or re.fullmatch('[0-9a-f]{64}',doctor_digest) is None or not callable(still_active)):
            raise ValueError('Protected briefing binding required')
        self.provider=provider;self.clinic=clinic;self.doctor=doctor_digest
        if type(enabled) is not bool or (enabled and (type(run_id) is not str or not 1<=len(run_id)<=256)):
            raise ValueError('Explicit finite briefing run required')
        self.active=still_active;self.enabled=enabled;self.run_id=run_id

    def _window(self,cur):
        from .family_pilot_window import locked_current_window
        window=locked_current_window(cur,self.clinic)
        if (window['run_id']!=self.run_id or window['duration_seconds']!=7200
                or not window['opens_at']<=window['database_now']<window['closes_at']):
            raise PermissionError('Current briefing run unavailable')
        return window

    def _configuration(self,cur):
        result=self.provider._config(cur,self.clinic)
        config=result[0]
        authority=getattr(self.provider,'_current_read_authority',None)
        if authority is None or authority(cur,config,authority._binding) is not True:
            raise PermissionError('Current briefing READ authority unavailable')
        if config.clinic_id!=self.clinic:raise PermissionError('Clinic mismatch')
        return result

    def tick(self):
        """Prepare once per current booking revision in [start-10min,start).

        Current configuration, consent, schedule and full occupancy evidence are
        re-read in one transaction. Uncertain change never prepares either time.
        Return counts only after COMMIT; exception means outcome not established.
        """
        if not self.enabled or self.active() is not True:return 0
        with self.provider.connect() as conn, closing(conn.cursor()) as cur:
            configuration=self._configuration(cur)
            professional,prepared=self.candidates_in_transaction(cur,_expected_configuration=configuration)
            # Expired, revoked, cancelled, pending or moved entries lose prepared text.
            # Attempted/unknown are never reopened. Metadata is retained as a tombstone.
            keep=[item[0] for item in prepared]
            cur.execute('''UPDATE nexus_family_pilot_events SET reply_text='',delivery_state='none'
                WHERE clinic_id=%s AND reply_payload->>'type'=%s
                    AND reply_payload->>'professional'=%s AND sender_digest=%s
                    AND delivery_state='queued' AND NOT (event_digest=ANY(%s::text[]))''',
                (self.clinic,KIND,professional,self.doctor,keep))
            added=0
            for identity,text,payload in prepared:
                cur.execute('''INSERT INTO nexus_family_pilot_events
                    (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state)
                    VALUES (%s,%s,%s,%s,%s::jsonb,'queued') ON CONFLICT (clinic_id,event_digest) DO NOTHING''',
                    (self.clinic,identity,self.doctor,text,json.dumps(payload,sort_keys=True)))
                added+=cur.rowcount
            if self._configuration(cur)!=configuration:
                raise PermissionError('Briefing configuration changed')
            window=self._window(cur)  # Recheck DB time after writes/waits, before commit.
            now=window['database_now']
            if any(not datetime.fromisoformat(payload['starts'])-timedelta(minutes=10)<=now<
                    datetime.fromisoformat(payload['starts']) for _,_,payload in prepared):
                raise PermissionError('Briefing preparation interval expired')
            if self.active() is not True:raise PermissionError('Supervisor paused')
        return added

    def candidates_in_transaction(self,cur,*,_expected_configuration=None):
        """Shared current-state validation for preparation and dedicated delivery.

        Caller owns transaction and rolls it back on any error. Reuses full
        projection/consent/fictional whitelist, never trusts queued text alone.
        """
        if not self.enabled or self.active() is not True:raise PermissionError('Briefing paused')
        if cur.connection.autocommit is not False:raise PermissionError('Transaction required')
        current=self._configuration(cur)
        if _expected_configuration is not None and current!=_expected_configuration:
            raise PermissionError('Briefing configuration changed')
        config=current[0]
        professional=config.practitioner.professional_id
        cur.execute(origin.SHARED_OCCUPANCY_LOCK_SQL,(origin.occupancy_lock_key(self.clinic,professional),))
        window=self._window(cur)
        read_occupancy_v3_in_transaction(cur,clinic_id=self.clinic,professional_id=professional,enabled=True)
        cur.execute('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE',
                    (self.clinic,self.doctor))
        doctor=cur.fetchone();permitted=doctor is not None and doctor[0]=='MEDICO' and doctor[1] is True
        cur.execute('''SELECT b.booking,b.revision,b.starts,b.ends,b.active,b.pending,
                f.motive,f.visit_kind,f.exams,f.exam_kind,c.consent_confirmed,c.role
            FROM morpheus_changes_v1.bookings b
            JOIN nexus_family_calendar_writes j ON j.clinic_id=b.clinic AND j.booking_id=b.booking
            JOIN nexus_family_pilot_bookings f ON f.clinic_id=j.clinic_id AND f.slot_id=j.slot_id
                AND f.contact_digest=j.contact_digest AND f.confirmation_event_digest=j.source_event_digest
            JOIN nexus_family_pilot_contacts c ON c.clinic_id=f.clinic_id AND c.contact_digest=f.contact_digest
            JOIN nexus_family_pilot_events e ON e.clinic_id=f.clinic_id
                AND e.event_digest=f.confirmation_event_digest AND e.sender_digest=f.contact_digest
            WHERE b.clinic=%s AND b.professional=%s AND b.calendar=%s AND b.unit=%s
                AND j.state='applied' AND e.recorded_at>=%s AND e.recorded_at<%s
                ORDER BY b.booking LIMIT 1001 FOR UPDATE OF b,f,c''',
            (self.clinic,professional,config.calendar_id,config.unit_id,window['opens_at'],window['closes_at']))
        rows=cur.fetchmany(1001)
        if len(rows)>1000:raise PermissionError('Briefing scope exceeds bound')
        cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]  # AFTER booking/contact locks
        prepared=[]
        from .family_pilot_pg import MOTIVE,VISIT,EXAMS,EXAM_KIND
        for booking,revision,start,end,active,pending,motive,visit,exams,exam_kind,consent,role in rows:
            if (not permitted or consent is not True or role not in ('PAI','ESPOSA','MAE','IRMA')
                    or active is not True or pending is not None or type(revision) is not int
                    or revision not in (0,1) or not start-timedelta(minutes=10)<=now<start):continue
            # This increment remains restricted to the existing fictitious pilot vocabulary.
            if (motive not in MOTIVE.values() or visit not in VISIT.values() or exams not in EXAMS.values()
                    or (exams=='sim' and exam_kind not in EXAM_KIND.values())
                    or (exams!='sim' and exam_kind is not None)):
                raise ValueError('Incomplete fictional briefing')
            text=professional_briefing_text(dict(motivo_consulta=motive,tipo_consulta=visit,
                possui_exames={'sim':True,'nao':False,'nao_sei':None}[exams],
                quais_exames=[exam_kind] if exams=='sim' else []))
            payload=dict(type=KIND,run_id=self.run_id,booking=booking,revision=revision,starts=start.isoformat(),
                ends=end.isoformat(),professional=professional,calendar=config.calendar_id,unit=config.unit_id)
            identity=hashlib.sha256(json.dumps([KIND,self.clinic,self.run_id,self.doctor,booking,revision,start.isoformat()],separators=(',',':')).encode()).hexdigest()
            prepared.append((identity,text,payload))
        return professional,prepared
