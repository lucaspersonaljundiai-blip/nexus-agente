"""Default-OFF proactive waitlist lane; distinct outbound origin, existing sender.

Only server-owned FIFO handoffs and encrypted enrolled recipients can be used.
No free-phone entrypoint, template fallback, retry, reservation or CREATE. Within
verified source conversation window only; missing/expired custody denies. Host
must inject independently provisioned custody and the existing admission lease.
"""
from contextlib import closing
from datetime import datetime
import hmac,json
from .family_waitlist_confirmation_bridge import FamilyWaitlistConfirmationBridge
from .family_waitlist_handoff_pg import canonical,fingerprint,payload
from .family_waitlist_renderer import render_waitlist_plan
from .family_pilot_pg import _digest

class FamilyWaitlistFirstOfferPG(FamilyWaitlistConfirmationBridge):
    def __init__(self,*,handoff,admission,recipients,enabled=False):
        from .family_waitlist_recipient_pg import FamilyWaitlistRecipientPG
        super().__init__(handoff=handoff,admission=admission,enabled=enabled)
        if (type(recipients) is not FamilyWaitlistRecipientPG or recipients.waitlist is not handoff.waitlist
                or not hmac.compare_digest(recipients.key,handoff.key)):
            raise ValueError('Exact independently encrypted waitlist custody required')
        self.recipients=recipients
    def _load(self,cur,contact,*,expected_read=None):
        configuration,p,session=self.handoff._context(cur,contact)
        cur.execute('''SELECT offer_json,session_sha,selection_payload,state FROM nexus_family_waitlist_handoffs
            WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s FOR UPDATE''',
            (self.handoff.waitlist.clinic,self.handoff.waitlist.run,p[0],contact))
        row=cur.fetchone()
        if row is None or row[1]!=session or row[3]!='planned':raise PermissionError('Current initial handoff required')
        offer=json.loads(row[0]);self.handoff._offer_gate(offer);plan=payload(offer,'select',self.handoff.key)
        if json.loads(row[2])!=plan:raise PermissionError('Initial payload changed')
        recipient=self.recipients.resolve(cur,clinic=offer['clinic'],run=offer['run'],contact=contact)
        deadline=datetime.fromisoformat(offer['expires'])
        if deadline>recipient.expires_at:raise PermissionError('Custody/window cannot cover advertised deadline')
        _,evidence=self.handoff._fresh(cur,contact,configuration,p,datetime.fromisoformat(offer['created']))
        if expected_read is not None and evidence!=expected_read:
            raise PermissionError('Persisted READ changed during dispatch preparation')
        return configuration,p,offer,plan,recipient,deadline
    def prepare(self):
        """One committed outbound ledger row, never an invented received event."""
        if not self.enabled:return None
        generation=self._fence();w=self.handoff.waitlist
        # A handoff was created after its own READ. Refresh again OUTSIDE SQL
        # so the first send can prove a READ at or after offer creation.
        evidence=w.refresh(w.clinic,w.active)
        if type(evidence) is not str or not evidence:raise PermissionError('New persisted READ required')
        with w.provider.connect() as conn,closing(conn.cursor()) as cur:
            cur.execute('''SELECT h.contact_digest FROM nexus_family_waitlist_handoffs h
                WHERE h.clinic_id=%s AND h.run_id=%s AND h.state='planned' AND h.expires_at>CLOCK_TIMESTAMP()
                AND NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_first_dispatch d
                    WHERE d.clinic_id=h.clinic_id AND d.operation_id=h.operation_id)
                ORDER BY h.created_at,h.operation_id LIMIT 1''',(w.clinic,w.run))
            row=cur.fetchone()
            if row is None:return None
            configuration,p,offer,plan,recipient,deadline=self._load(cur,row[0],expected_read=evidence)
            event=_digest(self.handoff.key,'family_waitlist_outbound_v1',w.clinic,w.run,p[0],offer['id'])
            # Origin is explicitly outbound; no fake provider ID/inbound audit.
            cur.execute('''INSERT INTO nexus_family_pilot_events
                (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state,origin_kind)
                VALUES(%s,%s,%s,%s,%s::jsonb,'queued','waitlist_outbound')''',
                (w.clinic,event,row[0],plan['text'],canonical(plan)))
            cur.execute('''INSERT INTO nexus_family_waitlist_first_dispatch
                (clinic_id,run_id,operation_id,event_digest,contact_digest,recipient_ref,source_event,
                 payload_sha,expires_at,generation)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (w.clinic,w.run,p[0],event,row[0],recipient.recipient_ref,recipient.source_event,
                 fingerprint(plan),deadline,generation))
            if cur.rowcount!=1:raise PermissionError('Initial dispatch already exists')
            self._finish(cur,configuration,deadline,generation)
        return event
    def authorize(self,cur,*,clinic,sender,event,state):
        if state not in ('queued','attempted') or clinic!=self.handoff.waitlist.clinic:
            raise PermissionError('Initial dispatch claim unavailable')
        generation=self._fence();contact=_digest(self.handoff.key,'family_contact',clinic,sender)
        configuration,p,offer,plan,recipient,deadline=self._load(cur,contact)
        if event!=_digest(self.handoff.key,'family_waitlist_outbound_v1',clinic,offer['run'],p[0],offer['id']):
            raise PermissionError('Wrong proactive origin namespace')
        cur.execute('''SELECT d.recipient_ref,d.source_event,d.payload_sha,d.expires_at,d.generation,
            e.sender_digest,e.reply_text,e.reply_payload,e.delivery_state,e.origin_kind
            FROM nexus_family_waitlist_first_dispatch d JOIN nexus_family_pilot_events e
            ON e.clinic_id=d.clinic_id AND e.event_digest=d.event_digest
            WHERE d.clinic_id=%s AND d.run_id=%s AND d.operation_id=%s AND d.event_digest=%s
            AND d.contact_digest=%s''',(clinic,offer['run'],p[0],event,contact))
        expected=(recipient.recipient_ref,recipient.source_event,fingerprint(plan),deadline,generation,
                  contact,plan['text'],plan,state,'waitlist_outbound')
        if cur.fetchone()!=expected or not hmac.compare_digest(sender,recipient.sender):
            raise PermissionError('Exact current outbound custody required')
        wire=render_waitlist_plan(to=recipient.sender,reply=plan['text'],plan=plan,offer=offer,
              digest_key=self.handoff.key,now=self._now(cur),step='select')
        self._finish(cur,configuration,deadline,generation)
        return plan,wire,fingerprint(plan),deadline,generation
    def tick(self,*,send_env):
        """Host worker with live admission; never retries attempted/UNKNOWN rows."""
        if not self.enabled:return None
        self._fence();self.prepare();w=self.handoff.waitlist
        with w.provider.connect() as conn,closing(conn.cursor()) as cur:
            cur.execute('''SELECT d.event_digest,d.contact_digest FROM nexus_family_waitlist_first_dispatch d
                JOIN nexus_family_pilot_events e ON e.clinic_id=d.clinic_id AND e.event_digest=d.event_digest
                WHERE d.clinic_id=%s AND d.run_id=%s AND e.delivery_state='queued' AND d.expires_at>CLOCK_TIMESTAMP()
                ORDER BY d.created_at,d.operation_id LIMIT 1''',(w.clinic,w.run))
            row=cur.fetchone()
            if row is None:return None
            recipient=self.recipients.resolve(cur,clinic=w.clinic,run=w.run,contact=row[1])
        from .family_pilot_send_once import send_prepared_reply_once
        return send_prepared_reply_once(send_env,clinic_id=w.clinic,sender=recipient.sender,
                event_digest=row[0],waitlist_bridge=self)
