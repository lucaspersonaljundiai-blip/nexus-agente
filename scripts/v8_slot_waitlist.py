"""Private V8 freed-slot dispatcher. No independent booking or Meta send.

Only existing authenticated, completed intakes awaiting availability can
receive an offer. The session's original two-action protocol and outbox send
it. A cancellation event can fund at most one five-minute exclusive offer.
"""
from contextlib import nullcontext
from datetime import timedelta
import re
from .v8_session_flow import offer_transition, instant
from .v8_session_store import _hash
from .v8_booking_changes import PROTECTED_SESSION


def reserve_offer(cur, snapshot, state, generation, change_id):
    """Part of the same transaction as the normal session offer transition."""
    if (snapshot['phase']!='NEEDS_OFFER' or snapshot['session_id']==PROTECTED_SESSION
            or snapshot['state'].get('access_status')!='NO_FREE_TEST_SLOTS'
            or snapshot['state'].get('initial_query_only') is True
            or not snapshot.get('last_user_at') or snapshot['state'].get('booking') is not None
            or len(state['options'])!=1 or generation!=snapshot['generation']+1):
        return False
    slot=state['options'][0]
    cur.execute("SELECT e.data_json FROM nexus_v7_test.v8_change_events e "
                "JOIN nexus_v7_test.v8_change_operations o USING(change_id) "
                "JOIN nexus_v7_test.v8_session_sessions source ON source.session_id=o.session_id "
                "WHERE e.change_id=%s AND e.event_ref='slot-release' AND e.event_kind='SLOT_FREED' "
                "AND o.kind='CANCEL' AND o.phase='APPLIED' AND source.sender_digest<>%s "
                "AND source.binding_json->>'phone_id'=%s FOR UPDATE OF e SKIP LOCKED",
                (change_id,snapshot['sender_digest'],snapshot['phone_id']))
    row=cur.fetchone()
    if row is None:
        return False
    event=row[0]
    if (any(event[k]!=snapshot[k] for k in ('clinic_id','calendar_id','professional_id','unit_id'))
            or event['original_slot_id']!=slot['slot_id']
            or instant(event['starts_at'])!=instant(slot['start'])
            or instant(event['ends_at'])!=instant(slot['end'])):
        return False
    # The matching released legacy row serializes even a direct ledger insert
    # racing this offer; the insert trigger takes this same row lock.
    cur.execute("SELECT run_id FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s "
                "AND slot_id=%s AND released_at IS NOT NULL ORDER BY released_at DESC,run_id DESC LIMIT 1 FOR UPDATE",
                (snapshot['clinic_id'],snapshot['calendar_id'],slot['slot_id']))
    if cur.fetchone() is None:
        return False
    cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s "
                "AND slot_id=%s AND release_change_id=%s AND released_at IS NOT NULL) "
                "AND NOT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s "
                "AND slot_id=%s AND released_at IS NULL) "
                "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers WHERE clinic_id=%s AND calendar_id=%s "
                "AND starts_at<%s AND ends_at>%s AND expires_at>clock_timestamp()) "
                "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_booking_current WHERE calendar_id=%s "
                "AND state='ACTIVE' AND starts_at<%s AND ends_at>%s)",
                (snapshot['clinic_id'],snapshot['calendar_id'],slot['slot_id'],change_id,
                 snapshot['clinic_id'],snapshot['calendar_id'],slot['slot_id'],
                 snapshot['clinic_id'],snapshot['calendar_id'],instant(slot['end']),instant(slot['start']),
                 snapshot['calendar_id'],instant(slot['end']),instant(slot['start'])))
    if cur.fetchone()!=(True,):
        return False
    cur.execute("SELECT clock_timestamp()")
    now=cur.fetchone()[0]
    deadline=instant(state['offer_expires_at'])
    if not now<deadline<=min(now+timedelta(minutes=5),instant(snapshot['expires_at']),instant(slot['start'])-timedelta(minutes=5)):
        return False
    cur.execute("INSERT INTO nexus_v7_test.v8_slot_waitlist_offers(change_id,event_ref,session_id,generation,"
                "clinic_id,calendar_id,slot_id,starts_at,ends_at,expires_at) "
                "VALUES(%s,'slot-release',%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (change_id,snapshot['session_id'],generation,snapshot['clinic_id'],snapshot['calendar_id'],
                 slot['slot_id'],instant(slot['start']),instant(slot['end']),deadline))
    return cur.rowcount==1


class SlotWaitlist:
    def __init__(self,*,store,calendar,binding,phone_id,professional_sender,resource_lock,clock,
                 authority,stop_requested=lambda:False):
        self.store,self.calendar,self.binding,self.phone_id,self.professional_sender=(
            store,calendar,dict(binding),phone_id,professional_sender)
        self.resource_lock,self.clock,self.authority,self.stop_requested=resource_lock,clock,authority,stop_requested

    def permits(self,slot,*,session=None,_dispatch_read=False):
        """Read guard for normal CREATE and native rescheduling (interval overlap)."""
        if not self.authority():
            raise PermissionError('Waitlist authority unavailable')
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT session_id,generation FROM nexus_v7_test.v8_slot_waitlist_offers "
                        "WHERE clinic_id=%s AND calendar_id=%s AND starts_at<%s AND ends_at>%s "
                        "AND expires_at>clock_timestamp()",
                        (self.binding['clinic_id'],self.binding['calendar_id'],instant(slot['end']),instant(slot['start'])))
            active=cur.fetchall()
            if any(session is None or (sid,gen)!=(session['session_id'],session['generation']) for sid,gen in active):
                return False
            if session is not None and session['state'].get('waitlist_change_id'):
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id=%s "
                            "AND session_id=%s AND generation=%s AND slot_id=%s AND expires_at>clock_timestamp())",
                            (session['state']['waitlist_change_id'],session['session_id'],session['generation'],slot['slot_id']))
                if cur.fetchone()!=(True,):
                    return False
            if _dispatch_read:
                # Read-only dispatcher availability: tick already checks the
                # entire cohort under the calendar lock, then claims its attempt.
                return True
            cur.execute("SELECT e.change_id FROM nexus_v7_test.v8_change_events e "
                        "WHERE e.event_kind='SLOT_FREED' AND e.event_ref='slot-release' "
                        "AND e.data_json->>'clinic_id'=%s AND e.data_json->>'calendar_id'=%s "
                        "AND e.data_json->>'professional_id'=%s AND e.data_json->>'unit_id'=%s "
                        "AND (e.data_json->>'starts_at')::timestamptz<%s "
                        "AND (e.data_json->>'ends_at')::timestamptz>%s "
                        "AND (e.data_json->>'starts_at')::timestamptz>clock_timestamp()+interval '10 minutes' "
                        "AND (e.data_json->>'ends_at')::timestamptz<=clock_timestamp()+interval '2 days' "
                        "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers w WHERE w.change_id=e.change_id)",
                        (*[self.binding[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')],
                         instant(slot['end']),instant(slot['start'])))
            pending=[r[0] for r in cur.fetchall()]
        # Match the database admission policy: preserve a freed interval
        # for its live cohort before the first exclusive offer exists.
        # Pending input must not hide a patient from this protection.
        return not any(self._eligible(change_id,include_pending=True) for change_id in pending)

    def _pending(self):
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT e.change_id,e.data_json FROM nexus_v7_test.v8_change_events e "
                        "WHERE e.event_kind='SLOT_FREED' AND e.event_ref='slot-release' "
                        "AND e.data_json->>'clinic_id'=%s AND e.data_json->>'calendar_id'=%s "
                        "AND e.data_json->>'professional_id'=%s AND e.data_json->>'unit_id'=%s "
                        "AND (e.data_json->>'starts_at')::timestamptz>clock_timestamp()+interval '10 minutes' "
                        "AND (e.data_json->>'ends_at')::timestamptz<=clock_timestamp()+interval '2 days' "
                        "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers w WHERE w.change_id=e.change_id) "
                        "ORDER BY e.created_at,e.change_id LIMIT 20",
                        tuple(self.binding[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')))
            return cur.fetchall()

    def record_priority(self,session_id,*,urgency_level,decision_ref,expires_at,operator_authority):
        """Private owner API only. Caller must verify the clinician decision.
        No public webhook invokes this method. The opaque decision reference
        identifies the clinical review without storing its medical contents.
        """
        if (not callable(operator_authority) or operator_authority() is not True
                or not self.authority() or type(urgency_level) is not int or urgency_level not in (1,2,3)
                or type(decision_ref) is not str or re.fullmatch(r'[0-9a-f]{64}',decision_ref) is None):
            raise PermissionError('Authorized clinical ranking required')
        deadline=instant(expires_at)
        review=getattr(self,'review',None)
        item=dict(kind='SESSION',id=session_id)
        with (review.serialized(item) if review is not None else nullcontext(True)) as guarded:
            if not guarded:
                return 'BUSY'
            if review is not None and review.blocked(item):
                return 'DENIED'
            with self.store.leader_lock(session_id) as leader:
                if not leader:
                    return 'BUSY'
                with self.resource_lock(self.binding) as acquired:
                    if not acquired:
                        return 'BUSY'
                    with self.store.owner_transaction() as cur:
                        snapshot=self.store._session(cur,session_id,locked=True)
                        if (snapshot is None or session_id==PROTECTED_SESSION
                                or snapshot['phase']!='NEEDS_OFFER'
                                or snapshot['state'].get('access_status')!='NO_FREE_TEST_SLOTS'
                                or snapshot['state'].get('initial_query_only') is True
                                or snapshot.get('self_review_approved') is not True
                                or any(snapshot[k]!=self.binding[k] for k in ('clinic_id','calendar_id','professional_id','unit_id'))
                                or snapshot['phone_id']!=self.phone_id
                                or snapshot['professional_sender']!=self.professional_sender
                                or not self.authority() or operator_authority() is not True):
                            raise PermissionError('Ranking scope unavailable')
                        cur.execute("SELECT clock_timestamp()")
                        at=cur.fetchone()[0]
                        if not at<deadline<=min(at+timedelta(hours=24),instant(snapshot['expires_at'])):
                            raise ValueError('Clinical priority expiry outside live session')
                        attempt=review.begin(item) if review is not None else None
                        if review is not None and attempt is None:
                            return 'BUSY'
                        cur.execute("INSERT INTO nexus_v7_test.v8_waitlist_priority "
                                    "(session_id,decision_ref,binding_hash,urgency_level,expires_at) "
                                    "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                    (session_id,decision_ref,snapshot['binding_hash'],urgency_level,deadline))
                        if cur.rowcount==1:
                            result='RECORDED'
                        else:
                            cur.execute("SELECT binding_hash,urgency_level,expires_at FROM nexus_v7_test.v8_waitlist_priority "
                                        "WHERE session_id=%s AND decision_ref=%s",(session_id,decision_ref))
                            result='ALREADY_RECORDED' if cur.fetchone()==(snapshot['binding_hash'],urgency_level,deadline) else 'CONFLICT'
                    # Only retire after the ranking transaction commits.
                    if review is not None:
                        review.finish(item,attempt)
                    return result

    def _eligible(self,change_id,*,include_pending=False):
        # Keep held patients in the ranked cohort: filtering them out can
        # bypass FIFO or an uncertain clinical-priority update.
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT s.session_id FROM nexus_v7_test.v8_session_sessions s "
                        "JOIN nexus_v7_test.v8_change_operations o ON o.change_id=%s "
                        "JOIN nexus_v7_test.v8_session_sessions source ON source.session_id=o.session_id "
                        "LEFT JOIN LATERAL (SELECT p.urgency_level,p.expires_at FROM nexus_v7_test.v8_waitlist_priority p "
                        "WHERE p.session_id=s.session_id AND p.binding_hash=s.binding_hash "
                        "ORDER BY p.created_at DESC,p.decision_ref DESC LIMIT 1) priority ON true "
                        "WHERE s.clinic_id=%s AND s.calendar_id=%s AND s.binding_json->>'professional_id'=%s "
                        "AND s.binding_json->>'unit_id'=%s AND s.binding_json->>'phone_id'=%s "
                        "AND s.binding_json->>'professional_sender'=%s AND s.session_id<>%s "
                        "AND s.sender_digest<>source.sender_digest AND s.phase='NEEDS_OFFER' "
                        "AND s.origin_kind='FRESH_INTAKE' AND s.self_review_approved "
                        "AND s.state_json->>'access_status'='NO_FREE_TEST_SLOTS' "
                        "AND COALESCE(s.state_json->>'initial_query_only','false')<>'true' "
                        "AND (s.state_json->>'last_user_at')::timestamptz>clock_timestamp()-interval '24 hours' "
                        "AND s.expires_at>clock_timestamp()+interval '5 minutes' "
                        "AND (%s OR NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_inbox i WHERE i.session_id=s.session_id "
                        "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events e WHERE e.session_id=i.session_id "
                        "AND e.inbox_event_digest=i.event_digest))) "
                        "ORDER BY CASE WHEN priority.expires_at>clock_timestamp() THEN priority.urgency_level ELSE 1 END DESC,"
                        "s.confirmed_at,s.session_id",
                        (change_id,*[self.binding[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')],
                         self.phone_id,self.professional_sender,PROTECTED_SESSION,include_pending))
            ids=[r[0] for r in cur.fetchall()]
        return ids

    def tick(self):
        if not self.authority() or self.stop_requested():
            return 0
        for change_id,event in self._pending():
            for sid in self._eligible(change_id):
                if not self.authority() or self.stop_requested():
                    return 0
                review=getattr(self,'review',None)
                item=dict(kind='SESSION',id=sid)
                with (review.serialized(item) if review is not None else nullcontext(True)) as guarded:
                    if not guarded or (review is not None and review.blocked(item)):
                        break
                    with self.store.leader_lock(sid) as leader:
                        if not leader:
                            break
                        with self.resource_lock(self.binding) as acquired:
                            if not acquired:
                                return 0
                            snapshot=self.store.snapshot(sid)
                            ranked=self._eligible(change_id)
                            if snapshot is None or ranked[:1]!=[sid]:
                                break
                            # A lower-ranked patient may have an unacknowledged
                            # promotion to urgent priority. Freeze this cohort
                            # until durable attempts/reviews have been resolved.
                            if review is not None and any(review.blocked(dict(kind='SESSION',id=candidate))
                                                          for candidate in self._eligible(change_id,include_pending=True)):
                                break
                            slot=dict(slot_id=event['original_slot_id'],start=instant(event['starts_at']).isoformat(),
                                      end=instant(event['ends_at']).isoformat())
                            # Persist attempt before availability or offer transition.
                            attempt=review.begin(item) if review is not None else None
                            if review is not None and attempt is None:
                                break
                            read=getattr(self.calendar,'availability_for_waitlist',self.calendar.availability)
                            available=read([slot])
                            if available.get('status')!='AVAILABLE':
                                return 0
                            if slot not in available.get('slots',[]):
                                if review is not None:
                                    review.finish(item,attempt)
                                break
                            now=self.clock()
                            transition=offer_transition(snapshot,[slot],checked_at=available['checked_at'],now=now)
                            transition['state'].pop('next_calendar_check_at',None)
                            transition['state'].pop('access_status',None)
                            transition['state']['waitlist_change_id']=change_id
                            transition['state']['offer_expires_at']=min(instant(transition['state']['offer_expires_at']),
                                instant(slot['start'])-timedelta(minutes=5)).isoformat()
                            result=self.store.commit_transition(sid,expected_revision=snapshot['revision'],
                                **transition,event_ref=_hash(['slot-freed',change_id]),event_kind='FRESH_OFFER',
                                release_change_id=change_id)
                            if result.get('status')=='COMMITTED':
                                if review is not None:
                                    review.finish(item,attempt)
                                return 1
                            # Preserve claim for private reconciliation.
                            return 0
        return 0
