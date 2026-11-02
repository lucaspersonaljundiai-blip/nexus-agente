"""Optional one-operation, process-local recipient handoff. Default off.

Only the signed WSGI host may call capture after an acknowledged ingest. No
sender is persisted or returned. The explicitly injected same-process supervisor
must schedule deadline cleanup, then call dispatch after the webhook returns.
No threads, queue, scheduler, credentials or network calls are created here.
Python memory erasure and instantaneous revocation are not guaranteed.
"""
from datetime import datetime,timedelta
from threading import Lock
import os
import re
import hashlib
import hmac
from .family_role_policy import role_allowed
from .family_pilot_pg import _parse,_digest
from .family_supervised_calendar_worker import SupervisedCalendarWorker
from .integration_envelope import inspect_signed_webhook


class EphemeralRecipientHandoff:
    def __init__(self, *, worker, schedule_expiry, clock, can_execute=None, enabled=False):
        if (enabled is not True or type(worker) is not SupervisedCalendarWorker
                or not callable(schedule_expiry) or not callable(clock)
                or (can_execute is not None and not callable(can_execute))):
            raise ValueError('Explicit same-process supervisor required')
        self._worker,self._schedule,self._clock=worker,schedule_expiry,clock
        self._pid=os.getpid();self._lock=Lock();self._entry=None
        self._can_execute=can_execute if can_execute is not None else lambda:True

    def __repr__(self):return 'EphemeralRecipientHandoff(<redacted>)'

    def _check_process(self):
        if os.getpid()!=self._pid:
            # Do not use an inherited lock after fork. Drop the inherited value
            # even if a timer closure still holds the entry object.
            if self._entry is not None:self._entry['sender']=None
            self._entry=None
            raise PermissionError('Recipient handoff unavailable')

    def _current(self,entry,state):
        # Verify the immutable journal/contact/event link and current operator
        # authority before CREATE and again before the existing sender claim.
        if entry.get('kind')=='cancellation':
            return self._worker._composition._cancel.current(entry,state)
        from contextlib import closing
        with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
            self._worker._provider._config(cur,entry['clinic'])
            cur.execute('''SELECT j.contact_digest,j.source_event_digest,j.state,
                c.role,c.consent_confirmed FROM nexus_family_calendar_writes j
                JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                AND c.contact_digest=j.contact_digest
                WHERE j.clinic_id=%s AND j.operation_id=%s''',
                (entry['clinic'],entry['operation']))
            if (not role_allowed(entry['role']) or
                    cur.fetchone()!=(entry['contact'],entry['event'],state,entry['role'],True)):
                raise PermissionError('Recipient handoff unavailable')

    def _clear(self, entry):
        # Do not claim that Python physically erases previous string copies.
        entry['sender']=None
        if self._entry is entry:self._entry=None
        timer=entry.get('timer')
        if timer is not None:timer.cancel()

    def cancel(self):
        self._check_process()
        with self._lock:
            if self._entry is not None:self._clear(self._entry)

    def permits_write(self):
        self._check_process()
        with self._lock:
            entry=self._entry
            return bool(entry is not None and entry.get('kind','confirmation') in ('confirmation','cancellation') and entry['running'] and
                        self._can_execute() is True and self._clock()<entry['deadline'])

    def capture(self, *, raw, turn, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Called synchronously ONLY after signed/routed ingest has committed.

        Scheduler must register nonblocking expiry in this same process; no
        worker, provider, DB, sender or thread is started during capture.
        """
        self._check_process()
        verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
        if verified.get('clinic_id')!=clinic_id:raise PermissionError('Recipient handoff unavailable')
        if type(turn) is not dict:raise PermissionError('Recipient handoff unavailable')
        meta=turn.get('_private_cancel') or turn.get('_private_staged')
        cancellation=turn.get('_private_cancel') is not None
        if cancellation and self._worker._composition._cancel is None:
            raise PermissionError('Cancellation unavailable')
        if (turn.get('new') is not True or turn.get('reply') is not None or
                type(meta) is not tuple or len(meta)!=6 or type(digest_key) is not bytes or len(digest_key)<32):
            raise PermissionError('Recipient handoff unavailable')
        clinic,contact,event_id,operation_id,raw_deadline,role=meta
        event=_parse(raw,phone_id=phone_id)
        if (event['kind']!='message' or event.get('input_kind')!='button_reply' or not role_allowed(role)
                or clinic!=clinic_id or clinic!=self._worker._authority._binding[1]
                or type(operation_id) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',operation_id)
                or event_id!=turn.get('event_digest')
                or event_id!=_digest(digest_key,'family_pilot_event',clinic,event['kind'],event['provider_id'],event.get('status',''))
                or contact!=_digest(digest_key,'family_contact',clinic,event['sender'])):
            raise PermissionError('Recipient handoff unavailable')
        now=self._clock();offer_expiry=datetime.fromisoformat(raw_deadline)
        session_expiry=self._worker._authority._context.expires_at
        if (now.tzinfo is None or now.utcoffset() is None or offer_expiry.tzinfo is None
                or offer_expiry.utcoffset() is None or session_expiry.tzinfo is None
                or session_expiry.utcoffset() is None):raise PermissionError('Recipient handoff unavailable')
        deadline=min(offer_expiry,session_expiry,now+timedelta(seconds=60))
        if not now<deadline or self._can_execute() is not True:raise PermissionError('Recipient handoff unavailable')
        entry={'kind':'cancellation' if cancellation else 'confirmation','clinic':clinic,'contact':contact,'event':event_id,'operation':operation_id,
               'role':role,'sender':event['sender'],'deadline':deadline,'running':False,'timer':None}
        self._retain(entry)

    def _retain(self,entry):
        deadline=entry['deadline']
        with self._lock:
            if self._entry is not None:
                if self._clock()>=self._entry['deadline']:self._clear(self._entry)
                else:raise PermissionError('Recipient handoff unavailable')
            self._entry=entry
        def expire():
            with self._lock:
                if self._entry is entry:self._clear(entry)
        try:
            timer=self._schedule(deadline,expire)
            if not callable(getattr(timer,'cancel',None)):raise ValueError()
            with self._lock:
                if self._entry is not entry or self._clock()>=deadline:
                    timer.cancel()
                    if self._entry is entry:self._clear(entry)
                    raise ValueError()
                entry['timer']=timer
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Recipient handoff unavailable') from None

    def capture_selection(self, *, raw, selection, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Retain a signed selection recipient only for its held prompt."""
        import json
        from contextlib import closing
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or type(selection) is not tuple or len(selection)!=4
                    or event.get('kind')!='message' or event.get('input_kind') not in ('list_reply','button_reply')):raise ValueError()
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            event_id=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            recovered=self._worker.recover_selection(clinic_id=clinic_id,contact_digest=contact,
                event_digest=event_id,choice=event['body'],digest_key=digest_key)
            if recovered!=selection:raise ValueError()
            clinic,contact,offer_id,event_id=selection
            with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._worker._provider._config(cur,clinic)
                cur.execute('''SELECT c.role,c.consent_confirmed,e.delivery_state FROM nexus_family_pilot_contacts c
                    JOIN nexus_family_pilot_events e ON e.clinic_id=c.clinic_id AND e.sender_digest=c.contact_digest
                    WHERE c.clinic_id=%s AND c.contact_digest=%s AND e.event_digest=%s''',(clinic,contact,event_id))
                row=cur.fetchone()
                if (row is None or len(row)!=3 or not role_allowed(row[0]) or row[1] is not True
                        or row[2] not in ('none','queued') or cur.fetchone() is not None):raise ValueError()
            _,raw_offer,_,_,_,_=self._worker._selected(clinic,contact,offer_id,selection_event_digest=event_id)
            expiry=datetime.fromisoformat(json.loads(raw_offer)['expires']);now=self._clock()
            deadline=min(expiry,self._worker._authority._context.expires_at,now+timedelta(seconds=60))
            if not now<deadline or self._can_execute() is not True:raise ValueError()
            self._retain({'kind':'selection','clinic':clinic,'contact':contact,'event':event_id,'operation':offer_id,
                'role':row[0],'sender':event['sender'],'deadline':deadline,'running':False,'timer':None})
        except Exception:
            raise PermissionError('Selection handoff unavailable; reconcile privately') from None

    def dispatch_pending_once(self, *, send_env):
        """Supervisor invokes explicitly after the webhook has returned."""
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is None:raise PermissionError('Recipient handoff unavailable')
            clinic,event,operation=entry['clinic'],entry['event'],entry['operation']
        return self.dispatch_once(clinic_id=clinic,event_id=event,operation_id=operation,send_env=send_env)

    def queue_task(self, *, send_env):
        """Bind a queue item to this exact retained entry, not a later one."""
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is not None and self._clock()>=entry['deadline']:
                self._clear(entry);entry=None
            if entry is None:
                raise PermissionError('Recipient handoff unavailable')
            clinic,event,operation=entry['clinic'],entry['event'],entry['operation']
        def run():
            self._check_process()
            with self._lock:
                if self._entry is not entry:raise PermissionError('Recipient handoff unavailable')
            if entry.get('kind')=='selection':return self.dispatch_selection_once(entry,send_env=send_env)
            return self.dispatch_once(clinic_id=clinic,event_id=event,operation_id=operation,send_env=send_env)
        def cleanup():
            self._check_process()
            with self._lock:
                if self._entry is entry:self._clear(entry)
        return run,cleanup

    def dispatch_selection_once(self,entry,*,send_env):
        """Refresh and validate before releasing and sending the held prompt."""
        self._check_process()
        with self._lock:
            if (self._entry is not entry or entry.get('kind')!='selection' or entry['running']
                    or self._clock()>=entry['deadline']):raise PermissionError('Selection handoff unavailable')
            entry['running']=True
        def active():
            with self._lock:
                return (self._entry is entry and self._can_execute() is True
                        and self._clock()<entry['deadline'])
        try:
            if not role_allowed(entry['role'],send_env):raise PermissionError('Recipient role unavailable')
            clinic,contact,offer,event=(entry['clinic'],entry['contact'],entry['operation'],entry['event'])
            evidence=self._worker.refresh_after_selection(clinic_id=clinic,contact_digest=contact,
                offer_id=offer,selection_event_digest=event,still_active=active)
            self._worker.selection_prompt(clinic_id=clinic,contact_digest=contact,offer_id=offer,
                selection_event_digest=event,evidence_id=evidence,still_active=active,release=True,expected_role=entry['role'])
            with self._lock:
                if self._entry is not entry or self._clock()>=entry['deadline'] or self._can_execute() is not True:
                    raise PermissionError('Selection handoff unavailable')
                sender=entry['sender'];self._clear(entry)
            from .family_pilot_send_once import send_prepared_reply_once
            def pre_http():
                def current():return self._can_execute() is True and self._clock()<entry['deadline']
                if not current():return False
                return self._worker.selection_prompt(clinic_id=clinic,contact_digest=contact,offer_id=offer,
                    selection_event_digest=event,evidence_id=evidence,still_active=current,release=False,expected_role=entry['role'])
            return send_prepared_reply_once(send_env,clinic_id=clinic,sender=sender,event_digest=event,
                                            pre_http_check=pre_http)
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Selection handoff unavailable; reconcile privately') from None

    def _recover_waitlist_confirmation(self, *, offer, binding, event, event_id, contact, key, now):
        """Prove the accepted v2 source without consuming or re-admitting it.

        The historical v1 interest protocol is deliberately not recoverable as
        booking consent. This only reacquires an already-staged journal entry.
        """
        from contextlib import closing
        from dataclasses import replace
        from .family_calendar_write_pg import _decode,_encode,_episode_template
        from .family_pilot_pg import _read_offer
        from .family_waitlist_handoff_pg import FamilyWaitlistHandoffPG,canonical,fingerprint,code,payload
        source=offer.get('waitlist_source')
        fields={'version','purpose','run','operation','selection_event','acceptance_event',
                'original_offer','original_offer_sha256','acceptance_read_ref'}
        handoff=getattr(self._worker._composition,'_waitlist_handoff',None)
        if (type(source) is not dict or set(source)!=fields or type(source['version']) is not int
                or source['version']!=2 or source['purpose']!='booking_confirmation'
                or type(handoff) is not FamilyWaitlistHandoffPG or binding.episode_id is None):
            raise PermissionError('Explicit booking confirmation source required')
        handoff._gate();handoff._booking_gate()
        clinic=binding.intent.clinic_id
        original=source['original_offer']
        if (type(original) is not dict or type(original.get('handoff_version')) is not int
                or original['handoff_version']!=2 or original.get('purpose')!='booking_confirmation'
                or _read_offer({'offer_snapshot':canonical(original)},clinic,contact,now)!=original
                or source['original_offer_sha256']!=fingerprint(original)
                or source['acceptance_event']!=event_id or source['selection_event']==event_id
                or not re.fullmatch('[0-9a-f]{64}',source['selection_event'])
                or (source['run'],source['operation'])!=(original.get('run'),original.get('operation'))
                or source['run']!=handoff.waitlist.run or clinic!=handoff.waitlist.clinic
                or original.get('slot')!=binding.slot_id
                or any(offer.get(k)!=original.get(k) for k in
                       ('id','clinic','contact','run','operation','slot','created','expires','ttl_seconds','handoff_version','purpose'))
                or source['acceptance_read_ref']!=binding.availability_ref
                or not hmac.compare_digest(event['body'],code(original,'accept',key))
                or not event['body'].startswith('NXW2.')):
            raise PermissionError('Exact v2 booking confirmation required')
        # The confirmed proposal may use newer READ evidence, never another
        # patient/resource/intent. It must remain the one offered originally.
        old=_decode(original['calendar_bindings'][binding.slot_id])
        fresh=_decode(offer['calendar_bindings'][binding.slot_id])
        expected=dict(original,selected_at=offer.get('selected_at'),
            calendar_bindings={binding.slot_id:_encode(fresh)},waitlist_source=source)
        if (offer!=expected or replace(old,availability_ref=fresh.availability_ref)!=fresh
                or _episode_template(binding)!=fresh):
            raise PermissionError('Waitlist proposal mapping changed')
        with self._worker._provider.connect() as conn,closing(conn.cursor()) as cur:
            self._worker._provider._config(cur,clinic)
            cur.execute("""SELECT offer_json,selection_payload,acceptance_payload,state,
                selection_event,selected_at,selection_delivery_event,selection_provider_ref,
                acceptance_event,accepted_at,acceptance_delivery_event,acceptance_provider_ref,
                acceptance_read_ref FROM nexus_family_waitlist_handoffs
                WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s""",
                (clinic,source['run'],source['operation'],contact))
            row=cur.fetchone()
            if (row is None or cur.fetchone() is not None or row[0]!=canonical(original)
                    or row[3]!='accepted' or row[4]!=source['selection_event']
                    or row[8]!=event_id or row[12]!=source['acceptance_read_ref']
                    or offer.get('selected_at')!=row[5].isoformat()
                    or row[1]!=canonical(payload(original,'select',key))
                    or row[2]!=canonical(payload(original,'accept',key))):
                raise PermissionError('Persisted accepted booking source required')
            cur.execute("""SELECT event_digest,recorded_at FROM nexus_family_pilot_events
                WHERE clinic_id=%s AND sender_digest=%s AND event_digest IN (%s,%s)""",
                (clinic,contact,row[4],event_id))
            events=cur.fetchall()
            stamps=dict(events)
            created=datetime.fromisoformat(original['created']);expires=datetime.fromisoformat(original['expires'])
            if (len(events)!=2 or set(stamps)!={row[4],event_id}
                    or not created<=stamps[row[4]]<=row[5]<stamps[event_id]<=row[9]<=now<expires):
                raise PermissionError('Distinct ordered authenticated inputs required')
            first=handoff._delivery(cur,contact,payload(original,'select',key),created,expires,stamps[row[4]])
            second=handoff._delivery(cur,contact,payload(original,'accept',key),created,expires,stamps[event_id],
                                    origin_event=row[4],origin_latest=row[5])
            if first!=(row[6],row[7]) or second!=(row[10],row[11]):
                raise PermissionError('Correlated delivery origin changed')

    def recover_redelivery(self, *, raw, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Reacquire only a still-staged exact confirmation from a signed replay.

        This read does not start work. Attempted/unknown/applied journals and
        previously claimed sends require separate reconciliation, never replay.
        """
        from contextlib import closing
        from .family_calendar_write_pg import _decode
        from .family_pilot_pg import _read_offer, _offer_code
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or clinic_id!=self._worker._authority._binding[1]
                    or type(digest_key) is not bytes or len(digest_key)<32
                    or event.get('kind')!='message' or event.get('input_kind')!='button_reply'):
                raise ValueError()
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            event_id=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._worker._provider._config(cur,clinic_id)
                cur.execute('''SELECT j.binding_json,j.state,b.confirmation_offer_snapshot,
                    e.delivery_state,e.reply_text,e.reply_payload,c.role,c.consent_confirmed
                    FROM nexus_family_calendar_writes j
                    JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
                      AND b.contact_digest=j.contact_digest AND b.slot_id=j.slot_id
                      AND b.confirmation_event_digest=j.source_event_digest
                    JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
                      AND e.event_digest=j.source_event_digest AND e.sender_digest=j.contact_digest
                    JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                      AND c.contact_digest=j.contact_digest
                    WHERE j.clinic_id=%s AND j.source_event_digest=%s AND j.contact_digest=%s''',
                    (clinic_id,event_id,contact))
                row=cur.fetchone()
                if row is None or cur.fetchone() is not None:raise ValueError()
            raw_binding,state,raw_offer,delivery,reply,payload,role,consent=row
            binding=_decode(raw_binding)
            now=self._clock();offer=_read_offer({'offer_snapshot':raw_offer},clinic_id,contact,now)
            if (state!='staged' or (delivery,reply,payload,consent)!=('none','',None,True) or not role_allowed(role)
                    or offer is None or binding.intent.clinic_id!=clinic_id
                    or binding.contact_digest!=contact or binding.source_event_digest!=event_id
                    or hashlib.sha256(raw_offer.encode()).hexdigest()!=binding.offer_sha256):
                raise ValueError()
            if 'waitlist_source' in offer:
                self._recover_waitlist_confirmation(offer=offer,binding=binding,event=event,event_id=event_id,
                    contact=contact,key=digest_key,now=now)
            elif (any(k in offer for k in ('handoff_version','purpose','slot_digest'))
                  or not hmac.compare_digest(event['body'],_offer_code(offer,binding.slot_id,'confirm',digest_key))):
                raise ValueError()
            turn={'new':True,'reply':None,'event_digest':event_id,
                '_private_staged':(clinic_id,contact,event_id,binding.intent.operation_id,offer['expires'],role)}
            self.capture(raw=raw,turn=turn,clinic_id=clinic_id,digest_key=digest_key,phone_id=phone_id,
                signature=signature,app_secret=app_secret,routes=routes)
        except Exception:
            raise PermissionError('Redelivery unavailable; reconcile privately') from None

    def dispatch_once(self, *, clinic_id, event_id, operation_id, send_env):
        """Supervisor calls only after webhook completion, in the SAME process.

        No automatic repeat on any failure. Existing sender owns the durable
        claim, exact digest, consent and role checks and uncertainty handling.
        """
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is None:raise PermissionError('Recipient handoff unavailable')
            if self._clock()>=entry['deadline']:
                self._clear(entry);raise PermissionError('Recipient handoff unavailable')
            if (entry['running'] or (clinic_id,event_id,operation_id)!=
                    (entry['clinic'],entry['event'],entry['operation'])):
                raise PermissionError('Recipient handoff unavailable')
            entry['running']=True
        try:
            if (self._can_execute() is not True or not role_allowed(entry['role'],send_env)):
                raise PermissionError('Recipient handoff unavailable')
            self._current(entry,'staged')
            if entry.get('kind')=='cancellation':
                progress=self._worker._composition._cancel.run_once(clinic=clinic_id,
                    contact=entry['contact'],operation=operation_id)
            else:
                progress=self._worker.run_once(clinic_id=clinic_id,operation_id=operation_id)
            if (progress.state!='applied' or progress.persisted is not True
                    or progress.confirmation_queued is not True):
                raise PermissionError('Recipient handoff unavailable')
            # Recheck the operator's session/policy after the potentially slow
            # provider call; sender separately rechecks contact consent & digest.
            self._current(entry,'applied')
            with self._lock:
                if (self._entry is not entry or self._clock()>=entry['deadline'] or entry['sender'] is None
                        or self._can_execute() is not True):
                    raise PermissionError('Recipient handoff unavailable')
                sender=entry['sender']
                self._clear(entry)  # consume before sender claim/HTTP
            from .family_pilot_send_once import send_prepared_reply_once
            def pre_http():
                if self._can_execute() is not True or self._clock()>=entry['deadline']:return False
                self._current(entry,'applied')
                return self._can_execute() is True and self._clock()<entry['deadline']
            return send_prepared_reply_once(send_env,clinic_id=clinic_id,sender=sender,event_digest=event_id,
                                            pre_http_check=pre_http)
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Recipient handoff unavailable; reconcile privately') from None
