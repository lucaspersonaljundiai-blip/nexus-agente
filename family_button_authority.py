"""Default-off family button -> existing CREATE owner. No new booking ledger.

Receipts use existing authenticated encryption/index custody. The family event
digest, Meta message ID/index and sender reference are separate persisted fields.
An administrator-approved exact intent is still required; buttons cannot invent it.
"""
import hashlib,hmac,json,secrets
from contextlib import contextmanager
from datetime import datetime,timedelta
from test_participant_create_pg import TestParticipantCreateProducer,_command,TestParticipantRejected
from nexus_adaptacao.family_pilot_pg import _parse,_digest,_offer_code,_read_offer
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.family_calendar_write_pg import _encode
from nexus_adaptacao.rules import Appointment

PURPOSE='family-authenticated-button-v1'

class FamilyButtonAuthority:
    def __init__(self,producer,*,digest_key,enabled=False):
        if type(producer) is not TestParticipantCreateProducer or type(digest_key) is not bytes or len(digest_key)<32:
            raise ValueError('Protected producer and fixed family digest key required')
        self.producer=producer;self.key=digest_key;self.enabled=enabled

    def _open(self,cur,clinic,event=None,contact=None):
        if self.enabled is not True or self.producer.enabled is not True:raise ValueError()
        if event is not None:
            cur.execute('''SELECT meta_locator,key_id,nonce,ciphertext FROM nexus_family_button_receipts
              WHERE clinic_id=%s AND family_event_digest=%s''',(clinic,event))
        else:
            cur.execute('''SELECT meta_locator,key_id,nonce,ciphertext FROM nexus_family_button_receipts
              WHERE clinic_id=%s AND family_contact_digest=%s ORDER BY received_at DESC,meta_locator LIMIT 1''',(clinic,contact))
        row=cur.fetchone()
        if not row:raise ValueError()
        store=self.producer.ingress._store
        d=store._open(PURPOSE,row[0],row[1:]);e=d['event']
        expected=store._index(PURPOSE,[clinic,e['provider_id']])
        if (bytes(row[0])!=expected or d['clinic']!=clinic or
            d['event_digest']!=_digest(self.key,'family_pilot_event',clinic,e['kind'],e['provider_id'],e.get('status',''))
            or d['contact_digest']!=_digest(self.key,'family_contact',clinic,e['sender'])
            or d['sender_ref']!=store._index('meta-authenticated-ingress-v1-sender',[clinic,d['channel'],e['sender']]).hex()
            or (event is not None and event!=d['event_digest'])
            or (contact is not None and contact!=d['contact_digest'])
            or d['routing_revision']!=self.producer.ingress._revision):raise ValueError()
        return d

    def capture(self,raw,signature):
        """Authenticate original payload, persist sealed receipt, then read back.
        No interpretation as consent here. Failures never cause automatic retry.
        """
        if self.enabled is not True:raise TestParticipantRejected('Button authority disabled')
        ingress=self.producer.ingress;store=ingress._store
        v=inspect_signed_webhook(raw,signature,app_secret=ingress._secret,clinic_phone_ids=ingress._routes)
        clinic=v['clinic_id'];channel=ingress._routes[clinic]
        e=_parse(raw,phone_id=channel)
        if e['kind']!='message':return None
        event=_digest(self.key,'family_pilot_event',clinic,e['kind'],e['provider_id'],'')
        contact=_digest(self.key,'family_contact',clinic,e['sender'])
        locator=store._index(PURPOSE,[clinic,e['provider_id']])
        with store._tx() as cur:
            now=store._now(cur,ingress._clock())
            d=dict(clinic=clinic,channel=channel,event=e,event_digest=event,contact_digest=contact,
                sender_ref=store._index('meta-authenticated-ingress-v1-sender',[clinic,channel,e['sender']]).hex(),
                routing_revision=ingress._revision,received_at=now.isoformat())
            envelope=store._seal(PURPOSE,locator,d)
            cur.execute('''INSERT INTO nexus_family_button_receipts
              (clinic_id,family_event_digest,family_contact_digest,meta_locator,received_at,key_id,nonce,ciphertext)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
              (clinic,event,contact,locator,now,*envelope))
            saved=self._open(cur,clinic,event=event)
            if any(saved[k]!=d[k] for k in d if k!='received_at'):raise ValueError()
        with store._tx() as cur:
            if self._open(cur,clinic,event=event)!=saved:raise ValueError()
        return event

    @contextmanager
    def __call__(self,clinic,contact):
        # Selection only, BEFORE caller transaction; authorization is re-read by begin.
        with self.producer.ingress._store._tx() as cur:
            d=self._open(cur,clinic,contact=contact)
            cur.execute('''SELECT roster_id FROM nexus_test_create_roster
              WHERE configuration::jsonb->>'clinic_id'=%s AND configuration::jsonb->>'sender_ref'=%s LIMIT 2''',
              (clinic,d['sender_ref']))
            rows=cur.fetchmany(2)
            if len(rows)!=1:raise TestParticipantRejected('Unique administrative roster required')
        yield _Owner(self,rows[0][0],clinic,contact)

class _Owner:
    def __init__(self,authority,roster,clinic,contact):
        self.a,self.roster,self.clinic,self.contact=authority,roster,clinic,contact
    def begin(self,cur):
        data=self.a.producer._roster(cur,self.roster,family=True)
        row,r,c,canonical,holds,config,now=data
        d=self.a._open(cur,self.clinic,contact=self.contact)
        if (r['sender_ref'],r['clinic_id'],r['channel_id'])!=(d['sender_ref'],self.clinic,d['channel']):raise ValueError()
        return data
    def check(self,cur,binding):
        _,r,c,_,_,_,_=self.begin(cur)
        cur.execute('SELECT consent_confirmed,role FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s FOR SHARE',
                    (self.clinic,self.contact))
        participant=cur.fetchone()
        if not participant or participant[0] is not True or participant[1] not in ('PAI','ESPOSA','MAE','IRMA'):return False
        cur.execute('SELECT intent_fingerprint FROM nexus_family_button_confirmations WHERE clinic_id=%s AND operation_id=%s',
                    (self.clinic,binding.intent.operation_id))
        if cur.fetchone() is not None:self.proof(cur,binding,'check')
        return (binding.intent==c.intent and binding.slot_id==c.slot_id
            and binding.contact_digest==self.contact)
    def appointments(self,cur,config,binding):
        _,_,c,_,holds,config_snapshot,_=self.begin(cur)
        own=False
        cur.execute('SELECT intent_fingerprint FROM nexus_family_button_confirmations WHERE clinic_id=%s AND operation_id=%s',
                    (self.clinic,binding.intent.operation_id))
        proof=cur.fetchone()
        if proof is not None:
            self.proof(cur,binding,'check');own=True
        exact=[h for h in holds if h.lane=='create' and h.booking_id==c.intent.booking_id
            and h.evidence_id=='1' and h.clinic_id==c.intent.clinic_id
            and h.professional_id==c.intent.professional_id and h.starts_at==c.intent.start
            and h.ends_at==c.intent.end and h.buffer_before_seconds==config_snapshot.content.buffer_before_seconds
            and h.buffer_after_seconds==config_snapshot.content.buffer_after_seconds]
        if own and len(exact)!=1:raise ValueError()
        # Expanded interval preserves seconds exactly; no rounded buffer conversion.
        return tuple(Appointment(h.booking_id,'occupied',h.professional_id,config.unit_id,
            h.occupied_start,h.occupied_end) for h in holds
            if not (own and h is exact[0]))

    def prepare(self,cur,binding):
        row,r,c,_,holds,config,now=self.begin(cur)
        if not self.check(cur,binding):raise ValueError()
        d=self.a._open(cur,self.clinic,event=binding.source_event_digest)
        cur.execute('''SELECT confirmation_offer_snapshot FROM nexus_family_pilot_bookings
          WHERE clinic_id=%s AND slot_id=%s AND contact_digest=%s AND confirmation_event_digest=%s FOR UPDATE''',
          (self.clinic,binding.slot_id,self.contact,binding.source_event_digest))
        saved=cur.fetchone()
        if not saved:raise ValueError()
        offer=_read_offer({'offer_snapshot':saved[0]},self.clinic,self.contact,now)
        if (offer is None or d['contact_digest']!=self.contact or d['sender_ref']!=r['sender_ref']
            or d['event'].get('input_kind')!='button_reply'
            or not hmac.compare_digest(d['event']['body'],_offer_code(offer,binding.slot_id,'confirm',self.a.key))
            or hashlib.sha256(saved[0].encode()).hexdigest()!=binding.offer_sha256):raise ValueError()
        if not datetime.fromisoformat(offer['created'])<=datetime.fromisoformat(d['received_at'])<=now:
            raise ValueError()
        confirmation='family-button-'+binding.source_event_digest
        c,canonical=_command(r['command_json'],confirmation)
        i=c.intent;before=config.content.buffer_before_seconds;after=config.content.buffer_after_seconds
        if any(h.occupied_start<i.end+timedelta(seconds=after) and h.occupied_end>i.start-timedelta(seconds=before) for h in holds):raise ValueError()
        cur.execute("SELECT nextval('nexus_test_create_fence_seq')");fence=cur.fetchone()[0]
        execution='test-exec-'+secrets.token_hex(24)
        delegation=self.a.producer.execution_delegation
        if delegation is None:raise ValueError()
        expiry=min(datetime.fromisoformat(r['execution_valid_until']),datetime.fromisoformat(r['valid_until']),config.content.valid_until,delegation.valid_until)
        if now>=expiry or type(fence) is not int or fence<1:raise ValueError()
        # Unique event/operation/booking and immutable recorded body consume the button once.
        cur.execute('''INSERT INTO nexus_family_button_confirmations
          (clinic_id,operation_id,booking_id,source_event_digest,contact_digest,roster_id,roster_revision,
           offer_json,binding_json,intent_fingerprint,confirmation_ref,execution_fence,confirmed_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
          (self.clinic,i.operation_id,i.booking_id,binding.source_event_digest,self.contact,self.roster,row[0],
           saved[0],_encode(binding),i.fingerprint,confirmation,fence,now))
        cur.execute('''INSERT INTO trinity_test_booking_claim
          (clinic_id,booking_id,slot_key,state,schema_version,confirmation_json,confirmation_ref,
           professional_id,starts_at,ends_at,buffer_before_seconds,buffer_after_seconds,
           execution_id,execution_fence,policy_version,execution_expires_at,occupancy_version,
           occupancy_revision,occupancy_state,buffer_policy_revision,buffer_policy_digest,occupancy_digest)
          VALUES(%s,%s,%s,'confirmed',2,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,2,1,'held',%s,%s,%s)''',
          (self.clinic,i.booking_id,c.idempotency_key,canonical,confirmation,i.professional_id,i.start,i.end,
           before,after,execution,fence,r['policy_version'],expiry,r['buffer_policy_revision'],r['buffer_policy_digest'],r['occupancy_digest']))
        self.proof(cur,binding,'claim')

    def proof(self,cur,binding,action):
        row,r,_,_,_,config,now=self.begin(cur)
        # begin() holds the shared occupancy transaction lock. This proof is
        # INSERT/SELECT-only under family_button_provenance_v1.sql custody;
        # FOR UPDATE would require forbidden UPDATE rights on insert-only evidence.
        cur.execute('''SELECT roster_id,roster_revision,offer_json,binding_json,intent_fingerprint,
          confirmation_ref,execution_fence,confirmed_at FROM nexus_family_button_confirmations
          WHERE clinic_id=%s AND operation_id=%s''',(self.clinic,binding.intent.operation_id))
        p=cur.fetchone()
        d=self.a._open(cur,self.clinic,event=binding.source_event_digest)
        if (not p or p[:2]!=(self.roster,row[0]) or p[3]!=_encode(binding)
            or p[4]!=binding.intent.fingerprint or d['contact_digest']!=self.contact
            or d['sender_ref']!=r['sender_ref']):raise ValueError()
        offer=_read_offer({'offer_snapshot':p[2]},self.clinic,self.contact,p[7])
        if (offer is None or d['event'].get('input_kind')!='button_reply'
            or not hmac.compare_digest(d['event']['body'],_offer_code(offer,binding.slot_id,'confirm',self.a.key))
            or hashlib.sha256(p[2].encode()).hexdigest()!=binding.offer_sha256):raise ValueError()
        if not datetime.fromisoformat(offer['created'])<=datetime.fromisoformat(d['received_at'])<=p[7]<=now:
            raise ValueError()
        c,canonical=_command(r['command_json'],p[5])
        if c.intent!=binding.intent:raise ValueError()
        return self.a.producer._persisted_execution(cur,r,c,canonical,config,now,p[5],p[6],action)

    def claim(self,cur,binding,*,recovery=False):
        from nexus_adaptacao.google_confirmed_create_owner_pg import stage_confirmed_create_in_transaction
        action='reconcile' if recovery else 'claim'
        c,_=self.proof(cur,binding,action)
        return stage_confirmed_create_in_transaction(cur,command=c,
            verify_producer=lambda:self.proof(cur,binding,action)[1],clock=self.a.producer.configurations._clock,
            action=action,enabled=self.a.enabled)
    def finalize(self,cur,binding,outcome):
        from nexus_adaptacao.google_confirmed_create_owner_pg import stage_confirmed_create_in_transaction
        c,_=self.proof(cur,binding,'finalize')
        return stage_confirmed_create_in_transaction(cur,command=c,
            verify_producer=lambda:self.proof(cur,binding,'finalize')[1],clock=self.a.producer.configurations._clock,
            action='finalize',state=outcome.state,event_id=outcome.event_id if outcome.state=='applied' else None,
            enabled=self.a.enabled)
