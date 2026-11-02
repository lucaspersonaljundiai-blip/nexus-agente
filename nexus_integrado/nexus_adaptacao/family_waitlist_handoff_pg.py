"""Default-OFF waitlist plans: immutable v1 interest, explicit future v2 booking consent.

This module does not send, hold, CREATE or provider WRITE. Consumption requires
real correlated delivered/read evidence for each exact distinct payload. The
separately enabled first-offer adapter owns outbound custody/dispatch; selection
responses use the separately enabled confirmation bridge.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime,timedelta
import hashlib,hmac,json,re,secrets
from .family_calendar_write_pg import BookingBinding,_encode,_decode
from .family_calendar_provider_pg import OfferRefreshRequired
from .family_pilot_pg import (_offer_code,_read_offer,MOTIVE,VISIT,EXAMS,EXAM_KIND)
from .family_waitlist_pg import ROLES,_digest
from .google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction

PREFIX='NXW1.'
BOOKING_PREFIX='NXW2.'
BOOKING_PURPOSE='booking_confirmation'

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True)
def fingerprint(value):return hashlib.sha256(canonical(value).encode()).hexdigest()
def protocol(offer):
    """Version of the consent protocol, independent of the bounded offer codec."""
    if 'handoff_version' not in offer and 'purpose' not in offer:return 1
    if (type(offer.get('handoff_version')) is int and offer['handoff_version']==2
            and offer.get('purpose')==BOOKING_PURPOSE):return 2
    raise PermissionError('Unknown waitlist consent protocol')

def code(offer,step,key):
    if step not in ('select','accept'):raise ValueError('Unknown waitlist action')
    if protocol(offer)==1:
        # Historical serialized payloads and MACs must never be upgraded.
        domain=canonical(['waitlist_handoff_v1',offer['run'],offer['operation'],offer['slot'],step])
        return PREFIX+_offer_code(offer,domain,'select' if step=='select' else 'confirm',key)[5:]
    domain=canonical(['waitlist_booking_confirmation_v2',BOOKING_PURPOSE,
        offer['run'],offer['operation'],offer['slot'],step,fingerprint(offer)])
    return BOOKING_PREFIX+_offer_code(offer,domain,'select' if step=='select' else 'confirm',key)[5:]

def payload(offer,step,key):
    version=protocol(offer)
    if version==1:
        return {'type':'nexus_waitlist_handoff_v1','offer_id':offer['id'],'step':step,
                'text':('Selecionar interesse nesta vaga. Nenhuma reserva ou garantia.' if step=='select'
                        else 'Registrar interesse. Nenhuma reserva ou garantia; confirmacao de reserva nao implementada.')
                        + ' Prazo absoluto para responder: ' + offer['expires'] + '. O prazo nao reinicia ao receber a mensagem.',
                'button':{'id':code(offer,step,key),'title':'Selecionar' if step=='select' else 'Aceitar interesse'}}
    return {'type':'nexus_waitlist_booking_v2','version':2,'purpose':BOOKING_PURPOSE,
            'offer_id':offer['id'],'step':step,
            'text':('Selecionar esta vaga para revisar a solicitacao de reserva. Esta etapa nao reserva a vaga.' if step=='select'
                    else 'Confirmar a solicitacao de reserva desta vaga. A reserva depende de disponibilidade e da confirmacao da agenda; ainda nao esta confirmada.')
                    + ' Prazo absoluto para responder: ' + offer['expires'] + '. O prazo nao reinicia ao receber a mensagem.',
            'button':{'id':code(offer,step,key),'title':'Selecionar' if step=='select' else 'Confirmar reserva'}}

@dataclass(frozen=True)
class BookingConfirmation:
    """Consumed explicit consent for the SAME transaction, not CREATE authority.

    Ingest must still admit, persist and stage this through the existing owner
    and journal. No provider call, success reply or hold is authorized here.
    """
    binding: BookingBinding
    offer_snapshot: str
    source_event_digest: str
    selection_event: str
    selected_at: datetime
    handoff_operation: str
    original_offer_sha256: str
    read_ref: str

class FamilyWaitlistHandoffPG:
    def __init__(self,*,waitlist,digest_key,enabled=False,booking_enabled=False):
        if type(enabled) is not bool or type(booking_enabled) is not bool or type(digest_key) is not bytes or len(digest_key)<32:
            raise ValueError('Explicit host handoff dependencies required')
        self.waitlist,self.key,self.enabled=waitlist,digest_key,enabled
        self.booking_enabled=booking_enabled
    def _gate(self):
        if not self.enabled or not self.waitlist.enabled or self.waitlist.active() is not True:
            raise PermissionError('Waitlist handoff unavailable')
    def _booking_gate(self):
        if self.booking_enabled is not True or getattr(self.waitlist.provider,'episodes_enabled',False) is not True:
            raise PermissionError('Episode-aware provider required for booking consent')
    def _offer_gate(self,offer):
        """Existing send/preview bridges must recheck this before v2 dispatch."""
        self._gate()
        if protocol(offer)==2:self._booking_gate()
    def invalidate(self,cur,contact):
        # Called under contact -> entry -> preparation lock order by PARAR/LEAVE.
        # No READ/config/window requirement: withdrawal must remain available.
        cur.execute("""UPDATE nexus_family_waitlist_handoffs SET state='invalidated'
            WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s AND state IN ('planned','selected','accepted')""",
            (self.waitlist.clinic,self.waitlist.run,contact))
    def _session(self,cur,contact,now):
        cur.execute("""SELECT stage,motive,visit_kind,exams,exam_kind,selected_slot,offer_snapshot
            FROM nexus_family_pilot_sessions WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE""",
            (self.waitlist.clinic,contact))
        row=cur.fetchone()
        if (not row or row[0]!='slots' or row[1] not in MOTIVE.values() or row[2] not in VISIT.values()
                or row[3] not in EXAMS.values() or (row[3]==EXAMS['1'] and row[4] not in EXAM_KIND.values())
                or row[5] is not None):raise PermissionError('Completed idle slot questionnaire required')
        if _read_offer({'offer_snapshot':row[6]},self.waitlist.clinic,contact,now) is not None:
            raise PermissionError('Another active offer owns the conversation')
        return fingerprint(list(row))
    def _context(self,cur,contact):
        self._gate();w=self.waitlist._window(cur);configuration=self.waitlist._configuration(cur);c=configuration[0]
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.waitlist.clinic,c.practitioner.professional_id),))
        read_occupancy_v3_in_transaction(cur,clinic_id=self.waitlist.clinic,professional_id=c.practitioner.professional_id,enabled=True)
        # Always contact before entry/preparation/handoff; PARAR does not need
        # the occupancy lock and must not deadlock against a reversed row order.
        cur.execute("SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE",(self.waitlist.clinic,contact))
        row=cur.fetchone()
        if row is None or row[0] not in ROLES or row[1] is not True or self.waitlist._busy(cur,contact):
            raise PermissionError('Current consenting unbooked patient required')
        cur.execute("SELECT state,config_sha FROM nexus_family_waitlist_entries WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s FOR UPDATE",(self.waitlist.clinic,self.waitlist.run,contact))
        if cur.fetchone()!=('prepared',configuration[2]):raise PermissionError('Explicit prepared entry required')
        cur.execute("""SELECT operation_id,slot_digest,binding_json,prepared_at,expires_at,state
            FROM nexus_family_waitlist_preparations WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s FOR UPDATE""",
            (self.waitlist.clinic,self.waitlist.run,contact))
        p=cur.fetchone()
        if p is None or p[5]!='prepared':raise PermissionError('Current preparation required')
        b=_decode(p[2]);now=self.waitlist._window(cur)['database_now']
        if not now<min(p[4],w['closes_at'],b.intent.start):raise PermissionError('Preparation expired')
        session=self._session(cur,contact,now)
        return configuration,p,session
    def _fresh(self,cur,contact,configuration,p,lower,*,strict=False):
        old=_decode(p[2])
        with self.waitlist.provider(self.waitlist.clinic,contact) as scope:
            scope.begin(cur)
            c,sha,evidence,started,snapshot,now=scope._load(cur,for_offer=True)
            if c!=configuration[0] or sha!=configuration[2]:raise PermissionError('Configuration changed')
            if not lower<=started<=now or (strict and started==lower):raise OfferRefreshRequired('New persisted READ required')
            options=scope.options(cur)
            matches=[b for _,b in options if b.slot_id==old.slot_id]
            if len(matches)!=1:raise PermissionError('Prepared vacancy no longer available')
            b=matches[0]
            # READ evidence may advance; every other approved mapping field
            # remains immutable. Never substitute another slot/config/patient.
            a=json.loads(_encode(old));v=json.loads(_encode(b));a.pop('availability_ref');v.pop('availability_ref')
            if a!=v or scope.check(cur,b) is not True:raise PermissionError('Prepared binding changed')
            return b,evidence
    def _finish(self,cur,configuration,deadline):
        if self.waitlist._configuration(cur)!=configuration:raise PermissionError('Authority changed')
        if self.waitlist._window(cur)['database_now']>=deadline:raise PermissionError('Handoff expired while locked')
        self._gate()
    def tick(self):
        if not self.enabled:return 0
        self._gate()
        if self.booking_enabled:self._booking_gate()
        # Candidate scan has no lease/authority. Every identity is revalidated
        # under the common lock after READ; this consumer already has fence lease.
        with self.waitlist.provider.connect() as conn,closing(conn.cursor()) as cur:
            self.waitlist._window(cur)
            cur.execute("""SELECT p.contact_digest FROM nexus_family_waitlist_preparations p
                WHERE p.clinic_id=%s AND p.run_id=%s AND p.state='prepared' AND p.expires_at>CLOCK_TIMESTAMP()
                AND NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_handoffs h WHERE h.clinic_id=p.clinic_id AND h.operation_id=p.operation_id)
                ORDER BY p.prepared_at,p.operation_id LIMIT 1""",(self.waitlist.clinic,self.waitlist.run))
            row=cur.fetchone()
        if row is None:return 0
        contact=row[0]
        evidence=self.waitlist.refresh(self.waitlist.clinic,self.waitlist.active)
        if type(evidence) is not str or not evidence:raise PermissionError('Persisted READ required')
        with self.waitlist.provider.connect() as conn,closing(conn.cursor()) as cur:
            configuration,p,session=self._context(cur,contact)
            binding,actual=self._fresh(cur,contact,configuration,p,p[3])
            if evidence!=actual:raise PermissionError('READ changed unexpectedly')
            w=self.waitlist._window(cur);created=w['database_now']
            ttl=int((min(p[4],w['closes_at'],binding.intent.start)-created).total_seconds())
            if not 1<=ttl<=300:raise PermissionError('No bounded handoff time')
            expires=created+timedelta(seconds=ttl)
            offer={'v':1,'id':secrets.token_hex(16).upper(),'clinic':self.waitlist.clinic,'contact':contact,
                'run':self.waitlist.run,'operation':p[0],'slot':binding.slot_id,'slot_digest':p[1],
                'created':created.isoformat(),'expires':expires.isoformat(),'ttl_seconds':ttl,
                'options':[[binding.slot_id,binding.intent.start.isoformat()]],'calendar_bindings':{binding.slot_id:_encode(binding)}}
            if self.booking_enabled:
                offer.update(handoff_version=2,purpose=BOOKING_PURPOSE)
            if _read_offer({'offer_snapshot':canonical(offer)},self.waitlist.clinic,contact,created)!=offer:
                raise PermissionError('Invalid bounded offer')
            plan=payload(offer,'select',self.key)
            cur.execute("""INSERT INTO nexus_family_waitlist_handoffs
                (clinic_id,run_id,operation_id,contact_digest,offer_id,offer_json,session_sha,selection_payload,expires_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (self.waitlist.clinic,self.waitlist.run,p[0],contact,offer['id'],canonical(offer),session,canonical(plan),expires))
            if cur.rowcount!=1:raise PermissionError('Handoff already exists; reconcile')
            self._finish(cur,configuration,expires)
            if protocol(offer)==2:self._booking_gate()
        return 1
    def _delivery(self,cur,contact,plan,not_before,expires,input_at,*,origin_event=None,origin_latest=None):
        # Server-owned evidence only. No caller supplied delivered=True or
        # provider ID can bypass the existing signed-status correlation ledger.
        if (origin_event is None)!=(origin_latest is None):raise ValueError('Incomplete causal origin')
        causal='';extra=()
        if origin_event is not None:
            _digest(origin_event)
            # A reply to selection uses that SAME authenticated input event.
            # recorded_at is its input timestamp, not a fabricated send time.
            causal=' AND e.event_digest=%s AND e.recorded_at<=%s'
            extra=(origin_event,origin_latest)
        cur.execute("""SELECT e.event_digest,r.provider_ref FROM nexus_family_pilot_events e
            JOIN nexus_family_reply_refs r ON r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
            WHERE e.clinic_id=%s AND e.sender_digest=%s AND e.reply_payload=%s::jsonb
              AND e.recorded_at>=%s AND e.recorded_at<%s AND e.recorded_at<%s
              AND e.delivery_state IN ('attempted','accepted','unknown')
              AND EXISTS(SELECT 1 FROM nexus_family_reply_receipts d WHERE d.clinic_id=r.clinic_id
                AND d.provider_ref=r.provider_ref AND d.provider_state IN ('delivered','read'))
            """+causal+" LIMIT 2",(self.waitlist.clinic,contact,canonical(plan),not_before,expires,input_at,*extra))
        rows=cur.fetchall()
        if len(rows)!=1:raise PermissionError('Exact correlated delivery required')
        return rows[0]
    def consume(self,cur,*,clinic,contact,event,text,input_kind):
        """Existing signed ingest calls AFTER INSERTing its immutable input event.
        Does not return/queue a reply or send its internal confirmation payload.
        """
        self._gate();_digest(contact);_digest(event)
        if clinic!=self.waitlist.clinic or input_kind not in ('button_reply','list_reply') or not re.fullmatch(r'NXW[12]\.[0-9a-f]{64}',text):
            raise PermissionError('Explicit signed waitlist action required')
        configuration,p,session=self._context(cur,contact)
        cur.execute("""SELECT offer_json,session_sha,selection_payload,acceptance_payload,state,selection_event,selected_at
            FROM nexus_family_waitlist_handoffs WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s FOR UPDATE""",
            (clinic,self.waitlist.run,p[0],contact))
        h=cur.fetchone()
        if h is None or h[1]!=session:raise PermissionError('Handoff/session mismatch')
        offer=json.loads(h[0]);version=protocol(offer)
        self._offer_gate(offer)
        if version==2:
            if canonical(offer)!=h[0]:raise PermissionError('Canonical booking proposal required')
        now=self.waitlist._window(cur)['database_now']
        if (_read_offer({'offer_snapshot':h[0]},clinic,contact,now)!=offer or offer['run']!=self.waitlist.run
                or offer['operation']!=p[0] or offer['slot_digest']!=p[1]):raise PermissionError('Stale handoff')
        deadline=datetime.fromisoformat(offer['expires'])
        cur.execute("SELECT sender_digest,recorded_at FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s",(clinic,event))
        source=cur.fetchone()
        if not source or source[0]!=contact or not datetime.fromisoformat(offer['created'])<=source[1]<deadline:
            raise PermissionError('Current signed input provenance required')
        if h[4]=='planned':
            step='select';lower=datetime.fromisoformat(offer['created']);plan=payload(offer,step,self.key)
            if json.loads(h[2])!=plan:raise PermissionError('Plan changed')
        elif h[4]=='selected':
            step='accept';lower=h[6];plan=payload(offer,step,self.key)
            if h[5]==event or not lower<source[1] or json.loads(h[3])!=plan:raise PermissionError('Distinct later acceptance required')
        else:raise PermissionError('Terminal handoff; no replay')
        if not hmac.compare_digest(text,code(offer,step,self.key)):raise PermissionError('Wrong waitlist action')
        delivery,provider_ref=self._delivery(cur,contact,plan,
            lower if step=='select' else datetime.fromisoformat(offer['created']),deadline,source[1],
            origin_event=h[5] if step=='accept' else None,origin_latest=lower if step=='accept' else None)
        binding,evidence=self._fresh(cur,contact,configuration,p,lower,strict=step=='accept')
        if binding.slot_id!=offer['slot']:raise PermissionError('Slot changed')
        if step=='select':
            cur.execute("""UPDATE nexus_family_waitlist_handoffs SET state='selected',selection_event=%s,
                selection_delivery_event=%s,selection_provider_ref=%s,selected_at=CLOCK_TIMESTAMP(),acceptance_payload=%s
                WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND state='planned'""",
                (event,delivery,provider_ref,canonical(payload(offer,'accept',self.key)),clinic,self.waitlist.run,p[0]))
        else:
            cur.execute("""UPDATE nexus_family_waitlist_handoffs SET state='accepted',acceptance_event=%s,
                acceptance_delivery_event=%s,acceptance_provider_ref=%s,accepted_at=CLOCK_TIMESTAMP(),acceptance_read_ref=%s
                WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND state='selected'""",
                (event,delivery,provider_ref,evidence,clinic,self.waitlist.run,p[0]))
        if cur.rowcount!=1:raise PermissionError('Concurrent or terminal handoff; reconcile')
        self._finish(cur,configuration,deadline)
        if version==2:self._booking_gate()
        if step=='accept' and version==2:
            # The proposal and delivered payloads remain untouched. This is a
            # separate final source snapshot, tied to explicit consent + fresh
            # READ and the original immutable proposal, for ingest to persist.
            original_sha=hashlib.sha256(h[0].encode()).hexdigest()
            final_offer=dict(offer,selected_at=lower.isoformat(),
                calendar_bindings={binding.slot_id:_encode(binding)},
                waitlist_source=dict(version=2,purpose=BOOKING_PURPOSE,run=offer['run'],
                    operation=p[0],selection_event=h[5],acceptance_event=event,
                    original_offer=offer,original_offer_sha256=original_sha,acceptance_read_ref=evidence))
            final=canonical(final_offer)
            if _read_offer({'offer_snapshot':final},clinic,contact,now)!=final_offer:
                raise PermissionError('Invalid final booking source')
            return BookingConfirmation(binding,final,event,h[5],lower,p[0],original_sha,evidence)
        return 'selected' if step=='select' else 'accepted'  # v1 remains interest only
