"""Default-OFF response to an authentic selection, never first/proactive offer.

Existing signed ingress and same-request sender only. No stored raw recipient,
new transport, scheduler, grant, receipt fabrication, hold or Calendar WRITE.
"""
from contextlib import closing
from datetime import datetime,timedelta,timezone
import hmac,json,re
from .family_waitlist_handoff_pg import FamilyWaitlistHandoffPG,canonical,fingerprint,payload,code
from .family_waitlist_renderer import render_waitlist_plan
from .family_pilot_pg import _digest
from .pilot_refresh_fence_pg import PostgresPilotRefreshFence

MAX_SOURCE_AGE=300

class FamilyWaitlistConfirmationBridge:
    def __init__(self,*,handoff,admission,enabled=False):
        if (type(enabled) is not bool or type(handoff) is not FamilyWaitlistHandoffPG
                or type(admission) is not PostgresPilotRefreshFence or admission._mode!='runtime'
                or admission.clinic_id!=handoff.waitlist.clinic or admission.run_id!=handoff.waitlist.run):
            raise ValueError('Exact admitted waitlist handoff required')
        self.handoff,self.admission,self.enabled=handoff,admission,enabled
    def _fence(self):
        if not self.enabled or not self.admission.has_current_operation():raise PermissionError('Current host admission required')
        self.handoff._gate();generation=self.admission.current_generation();s=self.admission.snapshot()
        if (s['generation']!=generation or s['state']!='RUNNING' or s['run_id']!=self.handoff.waitlist.run
                or s['group_id']!=self.admission.group_id or s['refresh_ready_until']is None
                or not s['database_now']<min(s['refresh_ready_until'],s['closes_at'],s['authority_until'])):
            raise PermissionError('Current finite refresh custody required')
        return generation
    @staticmethod
    def _now(cur):
        cur.execute('SELECT CLOCK_TIMESTAMP()');return cur.fetchone()[0]
    def _source(self,cur,parsed,clinic,contact,event):
        # _parse is NOT a signature verifier. The only supported caller is
        # composition.ingest after the existing WSGI signature/route gate.
        if (parsed.get('kind')!='message' or parsed.get('input_kind')not in('button_reply','list_reply')
                or clinic!=self.handoff.waitlist.clinic
                or _digest(self.handoff.key,'family_contact',clinic,parsed['sender'])!=contact
                or _digest(self.handoff.key,'family_pilot_event',clinic,'message',parsed['provider_id'],'')!=event):
            raise PermissionError('Exact signed selection source required')
        raw=parsed.get('provider_timestamp')
        if type(raw)is not str or re.fullmatch(r'[1-9][0-9]{9}',raw)is None:raise PermissionError('Meta source timestamp required')
        source=datetime.fromtimestamp(int(raw),timezone.utc);now=self._now(cur)
        if not source<=now<source+timedelta(seconds=MAX_SOURCE_AGE):raise PermissionError('Old or future Meta source')
        return source
    def preview(self,cur,*,parsed,clinic,contact,event):
        """Pure SQL preview; queued event cannot commit unless consume succeeds.
        Acceptance itself produces NO response. This does not send or claim.
        """
        self._fence();source=self._source(cur,parsed,clinic,contact,event)
        configuration,p,session=self.handoff._context(cur,contact)
        cur.execute('''SELECT offer_json,session_sha,state FROM nexus_family_waitlist_handoffs
            WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s FOR UPDATE''',
            (clinic,self.handoff.waitlist.run,p[0],contact))
        row=cur.fetchone()
        if row is None or row[1]!=session:raise PermissionError('Current handoff session required')
        offer=json.loads(row[0]);self.handoff._offer_gate(offer)
        if datetime.fromisoformat(offer['expires'])>source+timedelta(seconds=MAX_SOURCE_AGE):
            raise PermissionError('Advertised deadline exceeds source policy')
        step='select' if row[2]=='planned' else 'accept' if row[2]=='selected' else None
        if step is None or not hmac.compare_digest(parsed['body'],code(offer,step,self.handoff.key)):
            raise PermissionError('Exact current waitlist action required')
        return payload(offer,'accept',self.handoff.key)if step=='select'else None
    def record(self,cur,*,parsed,clinic,contact,event,plan):
        """AFTER real selection consume, in the same transaction as original
        queued event INSERT. No UPDATE(reply_payload), replacement or fake input.
        """
        generation=self._fence();source=self._source(cur,parsed,clinic,contact,event)
        configuration,p,session=self.handoff._context(cur,contact)
        cur.execute('''SELECT offer_json,session_sha,acceptance_payload,state,selection_event,selected_at
            FROM nexus_family_waitlist_handoffs WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s FOR UPDATE''',
            (clinic,self.handoff.waitlist.run,p[0],contact))
        row=cur.fetchone()
        if row is None or row[1]!=session or row[3]!='selected' or row[4]!=event:raise PermissionError('Selection did not commit its exact origin')
        offer=json.loads(row[0]);self.handoff._offer_gate(offer);expected=payload(offer,'accept',self.handoff.key)
        if plan!=expected or json.loads(row[2])!=expected:raise PermissionError('Confirmation plan differs')
        cur.execute('''SELECT sender_digest,reply_text,reply_payload,delivery_state FROM nexus_family_pilot_events
            WHERE clinic_id=%s AND event_digest=%s''',(clinic,event))
        if cur.fetchone()!=(contact,expected['text'],expected,'queued'):raise PermissionError('Original queued source event required')
        deadline=datetime.fromisoformat(offer['expires'])
        if deadline>source+timedelta(seconds=MAX_SOURCE_AGE):raise PermissionError('Advertised deadline exceeds source policy')
        cur.execute('''INSERT INTO nexus_family_waitlist_confirmation_dispatch
            (clinic_id,run_id,operation_id,selection_event,contact_digest,source_time,payload_sha,expires_at,generation)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (clinic,self.handoff.waitlist.run,p[0],event,contact,source,fingerprint(expected),deadline,generation))
        if cur.rowcount!=1:raise PermissionError('Dispatch already exists; no replay')
        self._finish(cur,configuration,deadline,generation)
    def _finish(self,cur,configuration,deadline,generation):
        self.handoff._finish(cur,configuration,deadline)
        if self._fence()!=generation or self._now(cur)>=deadline:raise PermissionError('Dispatch expired or generation changed')
    def authorize(self,cur,*,clinic,sender,event,state):
        """Before claim and again immediately before HTTP. Read-only apart from
        row locks. Caller already holds the real same-request admission lease.
        """
        if state not in('queued','attempted')or clinic!=self.handoff.waitlist.clinic:raise PermissionError('Invalid response claim')
        generation=self._fence();contact=_digest(self.handoff.key,'family_contact',clinic,sender)
        configuration,p,session=self.handoff._context(cur,contact)
        cur.execute('''SELECT d.source_time,d.payload_sha,d.expires_at,d.generation,h.offer_json,h.session_sha,
            h.acceptance_payload,h.state,h.selection_event,h.selected_at,e.sender_digest,e.reply_text,e.reply_payload,e.delivery_state
            FROM nexus_family_waitlist_confirmation_dispatch d
            JOIN nexus_family_waitlist_handoffs h ON h.clinic_id=d.clinic_id AND h.operation_id=d.operation_id
            JOIN nexus_family_pilot_events e ON e.clinic_id=d.clinic_id AND e.event_digest=d.selection_event
            WHERE d.clinic_id=%s AND d.run_id=%s AND d.operation_id=%s AND d.selection_event=%s AND d.contact_digest=%s
            ''',(clinic,self.handoff.waitlist.run,p[0],event,contact))
        row=cur.fetchone();now=self._now(cur)
        if (row is None or row[3]!=generation or row[5]!=session or row[7]!='selected' or row[8]!=event
                or row[10]!=contact or row[13]!=state or not row[0]<=now<min(row[2],row[0]+timedelta(seconds=MAX_SOURCE_AGE))):
            raise PermissionError('Exact live dispatch unavailable')
        offer=json.loads(row[4]);self.handoff._offer_gate(offer);expected=payload(offer,'accept',self.handoff.key)
        if (json.loads(row[6])!=expected or row[12]!=expected or row[11]!=expected['text']
                or row[1]!=fingerprint(expected)or row[2]!=datetime.fromisoformat(offer['expires'])):
            raise PermissionError('Dispatch payload or deadline changed')
        self.handoff._fresh(cur,contact,configuration,p,datetime.fromisoformat(offer['created']))
        wire=render_waitlist_plan(to=sender,reply=expected['text'],plan=expected,offer=offer,
             digest_key=self.handoff.key,now=now,step='accept')
        self._finish(cur,configuration,row[2],generation)
        return (expected,wire,row[1],row[2],generation)
    def before_http(self,*,clinic,sender,event,permit):
        with self.handoff.waitlist.provider.connect()as conn,closing(conn.cursor())as cur:
            current=self.authorize(cur,clinic=clinic,sender=sender,event=event,state='attempted')
            if current!=permit:raise PermissionError('Response authority changed')
