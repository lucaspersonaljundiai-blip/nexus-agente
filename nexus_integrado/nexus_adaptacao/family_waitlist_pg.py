"""Default-OFF explicit waitlist and bounded preparation, NEVER delivery/reservation.

Trusted signed-ingest hook, applied-cancel hook and existing fenced host consumer.
No phone, provider WRITE, automatic cascade or in-memory scheduling authority.
All methods own no commit except tick's explicit connection contexts.
"""
from contextlib import closing
from datetime import timedelta
import hashlib,json,re
from .family_pilot_window import locked_current_window
from .google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
from .pilot_occupancy_evidence_v3 import OccupancyV3
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
from .family_calendar_write_pg import _encode

JOIN='ENTRAR NA FILA'
LEAVE='SAIR DA FILA'
ROLES=('PAI','MAE','IRMA','ESPOSA')

def _digest(v):
    if type(v) is not str or re.fullmatch('[0-9a-f]{64}',v) is None:raise ValueError('Invalid provenance')
    return v

def _slot(config,start,end):
    return hashlib.sha256(json.dumps([config.clinic_id,config.calendar_id,
        config.practitioner.professional_id,config.unit_id,config.service.service_id,
        start.isoformat(),end.isoformat()],separators=(',',':')).encode()).hexdigest()

class FamilyWaitlistPG:
    def __init__(self,*,provider,clinic,run_id,still_active,refresh,enabled=False):
        if (type(enabled) is not bool or type(clinic) is not str or not clinic or
                type(run_id) is not str or not run_id or not callable(still_active) or not callable(refresh)):
            raise ValueError('Explicit finite waitlist host required')
        self.provider,self.clinic,self.run,self.active,self.refresh,self.enabled=provider,clinic,run_id,still_active,refresh,enabled
        self._handoff=None
        self._recipients=None
    def _window(self,cur):
        w=locked_current_window(cur,self.clinic)
        if (not self.enabled or self.active() is not True or w['run_id']!=self.run or
                w['duration_seconds']!=7200 or not w['opens_at']<=w['database_now']<w['closes_at']):
            raise PermissionError('Waitlist run unavailable')
        return w
    def _configuration(self,cur):
        c=self.provider._config(cur,self.clinic)
        auth=getattr(self.provider,'_current_read_authority',None)
        if auth is None or auth(cur,c[0],auth._binding) is not True:raise PermissionError('Current READ required')
        return c
    def _busy(self,cur,contact):
        cur.execute('''SELECT EXISTS(SELECT 1 FROM nexus_family_calendar_writes j
            LEFT JOIN morpheus_changes_v1.bookings b ON b.clinic=j.clinic_id AND b.booking=j.booking_id
            WHERE j.clinic_id=%s AND j.contact_digest=%s AND
              (j.state IN ('staged','attempted','unknown') OR b.active=TRUE OR b.pending IS NOT NULL
               OR (j.state='applied' AND b.booking IS NULL)))''',
            (self.clinic,contact))
        return cur.fetchone()==(True,)
    def record_action(self,cur,*,clinic,contact,event,action):
        """Only exact text actions from signed ingest AFTER its durable event INSERT.

        Consent is not waitlist opt-in. Unique entry never re-enrolls on replay.
        PARAR withdraws despite consent already being revoked by existing ingest.
        """
        if not self.enabled or clinic!=self.clinic or action not in (JOIN,LEAVE,'PARAR'):raise PermissionError()
        _digest(contact);_digest(event)
        cur.execute('''SELECT e.sender_digest,c.role,c.consent_confirmed,e.recorded_at FROM nexus_family_pilot_events e
            JOIN nexus_family_pilot_contacts c ON c.clinic_id=e.clinic_id AND c.contact_digest=e.sender_digest
            WHERE e.clinic_id=%s AND e.event_digest=%s AND e.sender_digest=%s FOR UPDATE OF e,c''',
            (clinic,event,contact))
        row=cur.fetchone()
        if not row or row[0]!=contact or row[1] not in ROLES:raise PermissionError('Patient provenance required')
        if action!=JOIN:
            cur.execute('''UPDATE nexus_family_waitlist_entries SET state='left',withdrawal_event=%s
                WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s AND state IN ('active','prepared')''',
                (event,clinic,self.run,contact))
            self._invalidate(cur,contact);return
        w=self._window(cur);configuration=self._configuration(cur);c=configuration[0]
        if not w['opens_at']<=row[3]<w['closes_at']:raise PermissionError('Current-run explicit action required')
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(clinic,c.practitioner.professional_id),))
        if row[2] is not True or self._busy(cur,contact):raise PermissionError('Consenting unbooked patient required')
        cur.execute('''INSERT INTO nexus_family_waitlist_entries
            (clinic_id,run_id,contact_digest,source_event,action,config_sha,calendar_id,professional_id,unit_id,service_id)
            VALUES(%s,%s,%s,%s,'join',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (clinic,self.run,contact,event,configuration[2],c.calendar_id,c.practitioner.professional_id,c.unit_id,c.service.service_id))
        self._window(cur)
        if self._configuration(cur)!=configuration:raise PermissionError('Configuration changed')
    def _invalidate(self,cur,contact):
        cur.execute('''UPDATE nexus_family_waitlist_preparations SET state='invalidated'
            WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s AND state='prepared' ''',
            (self.clinic,self.run,contact))
        if self._handoff is not None:self._handoff.invalidate(cur,contact)
    def record_release(self,cur,command):
        """Called AFTER the existing applied-lineage notice on the SAME cursor.
        Record only immutable cancellation evidence, never READ/network/selection.
        """
        if command.intent.operation!='cancel':return
        if not self.enabled or command.intent.clinic_id!=self.clinic:raise PermissionError()
        i=command.intent;o=command.origin
        current=command.current or OccupancyV3(o.clinic_id,o.professional_id,o.calendar_id,o.unit_id,
            o.service_id,o.booking_id,o.buffer_policy_revision,o.starts_at,o.ends_at,o.buffer_before_seconds,o.buffer_after_seconds)
        cur.execute('''SELECT o.state,o.operation,o.fingerprint,e.revision,e.source_booking_revision,
            e.source_occupancy_digest,e.result_occupancy_digest,b.active,b.pending,b.revision
            FROM morpheus_changes_v1.operations o JOIN morpheus_changes_v1.applied_events e
            ON e.clinic=o.clinic AND e.operation_id=o.operation_id
            JOIN morpheus_changes_v1.bookings b ON b.clinic=o.clinic AND b.booking=o.booking
            WHERE o.clinic=%s AND o.operation_id=%s AND o.booking=%s''',
            (self.clinic,i.operation_id,i.booking_id))
        revision=2 if command.current is not None else 1
        expected=('applied','cancel',i.fingerprint,revision,revision-1,current.occupancy_digest(),None,False,None,revision)
        if cur.fetchone()!=expected:raise PermissionError('Applied cancellation required')
        cur.execute('''INSERT INTO nexus_family_waitlist_vacancies
            (clinic_id,run_id,operation_id,booking_id,booking_revision,calendar_id,professional_id,unit_id,service_id,
             starts_at,ends_at,source_digest) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''',(self.clinic,self.run,i.operation_id,i.booking_id,revision,
            current.calendar,current.professional,current.unit,current.service,current.start,current.end,current.occupancy_digest()))
    def _close_expired(self,cur):
        cur.execute("UPDATE nexus_family_waitlist_vacancies SET state='closed' WHERE clinic_id=%s AND run_id=%s AND state='pending' AND starts_at<=CLOCK_TIMESTAMP()",(self.clinic,self.run))
    def _maintain(self,cur):
        self._close_expired(cur)
        cur.execute("UPDATE nexus_family_waitlist_preparations SET state='expired' WHERE clinic_id=%s AND run_id=%s AND state='prepared' AND expires_at<=CLOCK_TIMESTAMP()",(self.clinic,self.run))
        cur.execute("SELECT contact_digest FROM nexus_family_waitlist_preparations WHERE clinic_id=%s AND run_id=%s AND state='prepared'",(self.clinic,self.run))
        rows=cur.fetchmany(1001)
        if len(rows)>1000:raise PermissionError('Preparation bound exceeded')
        for (contact,) in rows:
            cur.execute("SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE",(self.clinic,contact))
            row=cur.fetchone()
            if row is None or row[0] not in ROLES or row[1] is not True or self._busy(cur,contact):
                self._invalidate(cur,contact)

    def tick(self):
        """At most one prepared recipient per cancellation, never queue/send/claim.
        READ executes outside SQL, then persisted evidence is checked under lock.
        """
        if not self.enabled or self.active() is not True:return 0
        with self.provider.connect() as conn,closing(conn.cursor()) as cur:
            w=self._window(cur);configuration=self._configuration(cur)
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.clinic,configuration[0].practitioner.professional_id),))
            self._maintain(cur)
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_family_waitlist_vacancies WHERE clinic_id=%s AND run_id=%s AND state='pending')",(self.clinic,self.run))
            pending=cur.fetchone()==(True,);lower=w['database_now']
            self._window(cur)
            if self._configuration(cur)!=configuration:raise PermissionError('Authority changed')
        if not pending:return 0
        evidence=self.refresh(self.clinic,self.active)  # host's existing supervised READ
        if type(evidence) is not str or not evidence:raise PermissionError('Persisted fresh READ required')
        with self.provider.connect() as conn,closing(conn.cursor()) as cur:
            w=self._window(cur);c=configuration[0]
            if self._configuration(cur)!=configuration:raise PermissionError('Configuration changed')
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.clinic,c.practitioner.professional_id),))
            read_occupancy_v3_in_transaction(cur,clinic_id=self.clinic,professional_id=c.practitioner.professional_id,enabled=True)
            cur.execute('''UPDATE nexus_family_waitlist_preparations SET state='expired'
                WHERE clinic_id=%s AND run_id=%s AND state='prepared' AND expires_at<=CLOCK_TIMESTAMP()''',(self.clinic,self.run))
            self._close_expired(cur)
            cur.execute('''SELECT operation_id,calendar_id,professional_id,unit_id,service_id,starts_at,ends_at
                FROM nexus_family_waitlist_vacancies WHERE clinic_id=%s AND run_id=%s AND state='pending'
                ORDER BY released_at,operation_id LIMIT 1 FOR UPDATE''',(self.clinic,self.run))
            vacancy=cur.fetchone()
            if vacancy is None:return 0
            op,calendar,professional,unit,service,start,end=vacancy
            if (calendar,professional,unit,service)!=(c.calendar_id,c.practitioner.professional_id,c.unit_id,c.service.service_id):
                raise PermissionError('Vacancy scope changed')
            cur.execute('''SELECT contact_digest,source_event,config_sha FROM nexus_family_waitlist_entries
                WHERE clinic_id=%s AND run_id=%s AND state='active'
                ORDER BY joined_at,sequence LIMIT 1001''',(self.clinic,self.run))
            entries=cur.fetchmany(1001)
            if len(entries)>1000:raise PermissionError('Waitlist bound exceeded')
            selected=None
            for contact,source,config_sha in entries:
                cur.execute('''SELECT c.role,c.consent_confirmed,e.sender_digest,e.recorded_at
                    FROM nexus_family_pilot_contacts c JOIN nexus_family_pilot_events e ON e.clinic_id=c.clinic_id
                    AND e.sender_digest=c.contact_digest WHERE c.clinic_id=%s AND c.contact_digest=%s
                    AND e.event_digest=%s FOR UPDATE OF c''',(self.clinic,contact,source))
                row=cur.fetchone()
                # PARAR locks contact -> entry -> preparation. Keep that order;
                # the FIFO scan is not a lease and must be rechecked after locks.
                cur.execute('''SELECT source_event,config_sha,state FROM nexus_family_waitlist_entries
                    WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s FOR UPDATE''',
                    (self.clinic,self.run,contact))
                if cur.fetchone()!=(source,config_sha,'active'):continue
                valid=(row and row[0] in ROLES and row[1] is True and row[2]==contact
                       and w['opens_at']<=row[3]<w['closes_at'] and config_sha==configuration[2])
                if not valid or self._busy(cur,contact):
                    cur.execute("UPDATE nexus_family_waitlist_entries SET state='invalidated' WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s AND state='active'",(self.clinic,self.run,contact))
                    self._invalidate(cur,contact);continue
                with self.provider(self.clinic,contact) as scope:
                    scope.begin(cur)
                    actual,sha,read_id,started,snap,now=scope._load(cur,for_offer=True)
                    if actual!=c or sha!=configuration[2] or read_id!=evidence or not lower<=started<=now:
                        raise PermissionError('READ snapshot not current')
                    options=scope.options(cur)
                    choices=[binding for _,binding in options if binding.intent.start==start and binding.intent.end==end]
                    if len(choices)>1:raise PermissionError('Ambiguous vacancy mapping')
                    if choices:selected=(contact,source,choices[0]);break
            if selected is None:return 0  # no cascade and no inferred opt-in
            contact,source,binding=selected
            w=self._window(cur)
            if self._configuration(cur)!=configuration:raise PermissionError('Authority changed')
            expires=min(w['database_now']+timedelta(seconds=300),w['closes_at'],start)
            if expires<=w['database_now']:raise PermissionError('Vacancy no longer future')
            cur.execute('''INSERT INTO nexus_family_waitlist_preparations
                (clinic_id,run_id,operation_id,contact_digest,source_event,slot_digest,binding_json,expires_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (self.clinic,self.run,op,contact,source,_slot(c,start,end),_encode(binding),expires))
            if cur.rowcount!=1:raise PermissionError('Attempt already exists; reconcile')
            cur.execute("UPDATE nexus_family_waitlist_entries SET state='prepared' WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s AND state='active'",(self.clinic,self.run,contact))
            if cur.rowcount!=1:raise PermissionError('Entry changed')
            cur.execute("UPDATE nexus_family_waitlist_vacancies SET state='prepared' WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND state='pending'",(self.clinic,self.run,op))
            if cur.rowcount!=1:raise PermissionError('Vacancy changed')
            if self._configuration(cur)!=configuration:raise PermissionError('Authority changed')
            final=self._window(cur)
            if final['database_now']>=expires:raise PermissionError('Preparation expired during commit staging')
            if self.active() is not True:raise PermissionError('Authority changed')
        return 1
