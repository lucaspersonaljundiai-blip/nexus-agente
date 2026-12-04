"""Owner-only reconciliation of an ambiguous V8 CREATE. Never calls POST.

The original deterministic ID and approval epoch are durable before CREATE.
A matching remote readback may repair the local receipt only after legacy
STOP closes the exact run. Absence after a timeout remains ambiguous.
"""
from datetime import timedelta
import hashlib
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent, WriteOutcome
from .v8_session_store import V8SessionStore, _hash, _json, _require, _validate_state
from .v8_session_calendar import CalendarSlot, _at

CLOSED = 'V7_RUN_CLOSED_CREATE_DISABLED'


def _intent(snapshot, epoch):
    cfg = epoch['config']
    claim = snapshot['state']['booking']
    if (epoch['purpose'] != 'BOOKING' or epoch['phase'] != 'HOLD'
            or epoch['outcome'] != 'PENDING_RECONCILIATION'
            or snapshot['phase'] != 'HOLD' or claim['status'] != 'UNKNOWN'
            or cfg['session_binding_hash'] != snapshot['binding_hash']
            or (cfg['run_id'],cfg['operation_ref']) != (claim['run_id'],claim['operation_ref'])
            or type(epoch['policy_revision']) is not int or epoch['policy_revision'] < 1):
        raise ValueError('RECONCILIATION_BINDING_UNAVAILABLE')
    slot = CalendarSlot.parse(cfg['selected_slot'])
    selected = next(s for s in snapshot['state']['options'] if s['slot_id']==snapshot['state']['selected_slot'])
    if slot != CalendarSlot.parse(selected):
        raise ValueError('RECONCILIATION_SLOT_MISMATCH')
    intent = WriteIntent(snapshot['clinic_id'],snapshot['calendar_id'],snapshot['professional_id'],
        snapshot['unit_id'],claim['run_id']+':'+claim['operation_ref'],claim['operation_ref'],
        'create',slot.start,slot.end)
    if cfg.get('google_event_id') != intent.event_id:
        raise ValueError('RECONCILIATION_EVENT_MISMATCH')
    return intent, slot


def _record(store, snapshot, epoch, status):
    if status not in ('MATCHED','ABSENT_UNCERTAIN','ABSENT_ACCESS_VERIFIED','SYNC_AUTH_ERROR','CONFLICT','UNAVAILABLE','STOP_PENDING'):
        raise ValueError('RECONCILIATION_STATUS_INVALID')
    with store.owner_transaction() as cur:
        current = store._session(cur,snapshot['session_id'],locked=True)
        if current is None or current['phase']!='HOLD':
            return
        cur.execute("SELECT clock_timestamp()")
        at=cur.fetchone()[0]
        ref=_hash([epoch['epoch_id'],'readback',int(at.timestamp())//60])
        cur.execute("SELECT 1 FROM nexus_v7_test.v8_session_events WHERE session_id=%s AND event_ref=%s",
                    (snapshot['session_id'],ref))
        if cur.fetchone() is None:
            store._event(cur,snapshot['session_id'],ref,'BOOKING_READBACK',
                         current['revision'],current['revision'],
                         {'epoch_id':epoch['epoch_id'],'status':status,
                          'google_event_id':epoch['config']['google_event_id']})


def _claim_readback(store,snapshot,epoch):
    """Persist the read attempt before network I/O, including on timeout.
    The session leader lock serializes attempts. The journal prevents a
    provider or credential outage from turning the worker into a tight loop.
    """
    with store.owner_transaction() as cur:
        current=store._session(cur,snapshot['session_id'],locked=True)
        if current is None or current['phase']!='HOLD':
            return False
        cur.execute("SELECT clock_timestamp()")
        at=cur.fetchone()[0]
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events "
                    "WHERE session_id=%s AND event_kind IN ('BOOKING_READBACK_ATTEMPT','BOOKING_READBACK') "
                    "AND created_at>clock_timestamp()-interval '60 seconds')",(snapshot['session_id'],))
        if cur.fetchone()!=(True,):
            return False
        ref=_hash([epoch['epoch_id'],'readback_attempt',at.isoformat()])
        store._event(cur,snapshot['session_id'],ref,'BOOKING_READBACK_ATTEMPT',
                     current['revision'],current['revision'],
                     {'epoch_id':epoch['epoch_id'],'google_event_id':epoch['config']['google_event_id']})
        return True


def _due(store, session_id):
    with store.owner_transaction() as cur:
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events "
                    "WHERE session_id=%s AND event_kind IN ('BOOKING_READBACK','BOOKING_READBACK_ATTEMPT') "
                    "AND created_at>clock_timestamp()-interval '60 seconds')",(session_id,))
        return cur.fetchone()==(True,)


def _legacy_match(store, snapshot, intent, slot):
    """Exact durable prior attempt; nothing may confirm an absent ledger row."""
    claim = snapshot['state']['booking']
    with store.owner_transaction() as cur:
        cur.execute("SELECT b.state,b.event_id,r.fence_state,r.relay_enabled "
                    "FROM nexus_v6_test.bookings b JOIN nexus_v6_test.runs r USING(run_id) "
                    "WHERE b.run_id=%s AND b.operation_ref=%s AND b.slot_id=%s "
                    "AND b.clinic_id=%s AND b.calendar_id=%s "
                    "AND r.clinic_id=b.clinic_id AND r.calendar_id=b.calendar_id",
                    (claim['run_id'],claim['operation_ref'],slot.slot_id,intent.clinic_id,intent.calendar_id))
        row=cur.fetchone()
        if row is None or row[2] not in ('HOLD','CLOSED') or row[3] is not False:
            return False
        if not (row[:2] in (('WRITE_ATTEMPTED',None),('PENDING_RECONCILIATION',None),('CONFIRMED',intent.event_id))):
            return False
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE')",
                    (claim['run_id'],))
        return cur.fetchone()==(True,)


def finalize_confirmed(store, session_id, epoch_id, observed):
    """Atomic V8 claim + session + epoch + immutable reconciliation proof.
    Called only after exact Google readback and successful legacy STOP.
    No credentials, provider payload or patient data are written to diagnostics.
    """
    def action(cur):
        session=store._session(cur,session_id,locked=True)
        _require(session is not None,'reconciliation_session_unavailable')
        epoch=store._epoch(cur,session_id,epoch_id)
        _require(epoch is not None,'reconciliation_epoch_unavailable')
        intent,slot=_intent(session,epoch)
        _require(type(observed) is WriteOutcome and observed.state=='applied'
                 and observed.event_id==intent.event_id and type(observed.etag) is str
                 and re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',observed.etag) is not None,
                 'reconciliation_exact_readback_required')
        claim=store._booking(cur,session_id)
        _require(claim is not None and claim['status']=='UNKNOWN'
                 and claim['run_id']==epoch['config']['run_id']
                 and claim['operation_ref']==epoch['config']['operation_ref'],
                 'reconciliation_claim_unavailable')
        cur.execute("SELECT b.state,b.event_id,r.fence_state,r.relay_enabled "
                    "FROM nexus_v6_test.bookings b JOIN nexus_v6_test.runs r USING(run_id) "
                    "WHERE b.run_id=%s AND b.operation_ref=%s AND b.slot_id=%s "
                    "AND b.clinic_id=%s AND b.calendar_id=%s "
                    "AND r.clinic_id=b.clinic_id AND r.calendar_id=b.calendar_id FOR SHARE OF r,b",
                    (claim['run_id'],claim['operation_ref'],slot.slot_id,intent.clinic_id,intent.calendar_id))
        _require(cur.fetchone()==('CONFIRMED',intent.event_id,'CLOSED',False),'reconciliation_stop_required')
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE')",
                    (claim['run_id'],))
        _require(cur.fetchone()==(True,),'reconciliation_lease_active')
        proof={'google_event_id':intent.event_id,'intent_sha256':intent.fingerprint,
               'etag_sha256':hashlib.sha256(observed.etag.encode()).hexdigest(),'stop_status':CLOSED}
        cur.execute("UPDATE nexus_v7_test.v8_session_booking_claims SET status='CONFIRMED',event_id=%s,"
                    "verified_at=clock_timestamp() WHERE session_id=%s AND status='UNKNOWN'",
                    (intent.event_id,session_id))
        _require(cur.rowcount==1,'reconciliation_claim_changed')
        claim=store._booking(cur,session_id)
        state=dict(session['state'])
        state['booking']={k:claim[k] for k in ('status','run_id','operation_ref','event_id','verified_at')}
        _validate_state(state,'BOOKED')
        cur.execute("UPDATE nexus_v7_test.v8_session_sessions SET phase='BOOKED',revision=revision+1,"
                    "state_json=%s::jsonb,updated_at=clock_timestamp() WHERE session_id=%s",
                    (_json(state),session_id))
        revision=session['revision']
        store._event(cur,session_id,_hash([epoch_id,'booking_reconciled']),'BOOKING_RECONCILED',
                     revision,revision+1,{'claim':claim,'readback':proof})
        cur.execute("UPDATE nexus_v7_test.v8_session_epochs SET phase='CLOSED',outcome_json=%s::jsonb,"
                    "updated_at=clock_timestamp() WHERE session_id=%s AND epoch_id=%s AND phase='HOLD'",
                    (_json('CONFIRMED'),session_id,epoch_id))
        _require(cur.rowcount==1,'reconciliation_epoch_changed')
        store._event(cur,session_id,_hash([epoch_id,'epoch_reconciled']),'EPOCH_RECONCILED',
                     revision+1,revision+1,{'epoch_id':epoch_id,'from_phase':'HOLD','phase':'CLOSED',
                     'prior_outcome':epoch['outcome'],'readback':proof})
        return {'status':'RECONCILED','session':store._session(cur,session_id)},True
    return store._write(action)


def reconcile_booking(store,provider,snapshot,*,resource_lock,clock):
    """Session leader lock must already be held by the private worker."""
    if not callable(resource_lock) or snapshot.get('phase')!='HOLD':
        return 'HOLD'
    try:
        epochs=[e for e in store.list_epochs(snapshot['session_id']) if e['purpose']=='BOOKING']
        if len(epochs)!=1 or not _due(store,snapshot['session_id']):
            return 'HOLD'
        epoch=epochs[0]
        intent,slot=_intent(snapshot,epoch)
        binding={k:snapshot[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')}
        with resource_lock(binding) as acquired:
            if acquired is not True or not provider.matches(snapshot):
                return 'HOLD'
            if not _claim_readback(store,snapshot,epoch):
                return 'HOLD'
            if not _legacy_match(store,snapshot,intent,slot):
                _record(store,snapshot,epoch,'STOP_PENDING')
                return 'HOLD'
            try:
                observed,http_status,probe=provider.readback_create(intent)
            except Exception as error:
                from .v8_session_calendar import CalendarUnavailable
                if isinstance(error,CalendarUnavailable) and error.status in ('ACCESS_UNAVAILABLE','ACCESS_RENEWAL_REQUIRED','TOKEN_UNAVAILABLE','DENIED'):
                    _record(store,snapshot,epoch,'SYNC_AUTH_ERROR')
                    print('V8_RECONCILIATION_SYNC_AUTH_ERROR',flush=True)
                    return 'HOLD'
                _record(store,snapshot,epoch,'UNAVAILABLE')
                return 'HOLD'
            if probe=='SYNC_AUTH_ERROR' or http_status in (401,403):
                _record(store,snapshot,epoch,'SYNC_AUTH_ERROR')
                print('V8_RECONCILIATION_SYNC_AUTH_ERROR',flush=True)
                return 'HOLD'
            if type(observed) is not WriteOutcome or observed.state!='applied' or observed.event_id!=intent.event_id:
                status=('ABSENT_ACCESS_VERIFIED' if probe=='ACCESS_VERIFIED' else
                        'ABSENT_UNCERTAIN') if http_status==404 else ('CONFLICT' if getattr(observed,'state',None)=='conflict' else 'UNAVAILABLE')
                _record(store,snapshot,epoch,status)
                return 'HOLD'
            from .v6_pg_ledger import V6PgStore
            from .v6_independent_booking import Request
            claim=snapshot['state']['booking']
            ledger=V6PgStore(provider.owner_connect,run_id=claim['run_id'],clinic_id=intent.clinic_id,calendar_id=intent.calendar_id)
            if not ledger.confirm_once(Request(claim['run_id'],intent.clinic_id,claim['operation_ref'],slot.slot_id),intent.event_id):
                _record(store,snapshot,epoch,'MATCHED')
                return 'HOLD'
            if provider.stop(epoch['config']['legacy_config'],epoch['policy_revision'])!=CLOSED:
                _record(store,snapshot,epoch,'STOP_PENDING')
                return 'HOLD'
            result=finalize_confirmed(store,snapshot['session_id'],epoch['epoch_id'],observed)
            return 'RECONCILED' if result.get('status')=='RECONCILED' else 'HOLD'
    except Exception:
        # Keep the original durable claim; no write or release on uncertainty.
        return 'HOLD'


def recover_closed_booking_epoch(store,provider,snapshot,*,resource_lock):
    """Recover the missing final journal entry after a proven legacy STOP.

    No Google request, new authorization, lease, or booking is created.
    Only the exact normal STOP_ATTEMPTED -> CLOSED transition is repaired.
    Caller already owns the session leader lock.
    """
    if snapshot.get('phase')!='BOOKED' or not callable(resource_lock):
        return 'HOLD'
    try:
        sid=snapshot['session_id']
        binding={k:snapshot[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')}
        with resource_lock(binding) as acquired:
            if acquired is not True or not provider.matches(snapshot):
                return 'HOLD'
            def action(cur):
                current=store._session(cur,sid,locked=True)
                _require(current is not None and current==snapshot,'recovery_snapshot_changed')
                claim=store._booking(cur,sid)
                _require(claim is not None and claim['status']=='CONFIRMED','recovery_claim_unverified')
                cur.execute("SELECT epoch_id FROM nexus_v7_test.v8_session_epochs "
                            "WHERE session_id=%s AND purpose='BOOKING'",(sid,))
                rows=cur.fetchall()
                _require(len(rows)==1,'recovery_epoch_ambiguous')
                epoch=store._epoch(cur,sid,rows[0][0])
                if epoch['phase']=='CLOSED' and epoch['outcome']=='CONFIRMED':
                    return {'status':'ALREADY_CLOSED'},False
                _require(epoch['phase']=='STOP_ATTEMPTED' and epoch['outcome'] is None
                         and type(epoch['policy_revision']) is int and epoch['policy_revision']>0,
                         'recovery_epoch_not_eligible')
                cfg=epoch['config']
                slot=CalendarSlot.parse(cfg['selected_slot'])
                state=current['state']
                selected=next(s for s in state['options'] if s['slot_id']==state['selected_slot'])
                _require(slot==CalendarSlot.parse(selected),'recovery_slot_mismatch')
                identity=_hash([sid,current['binding_hash'],current['generation'],selected,
                    state['selection_event_digest'],state['confirmation_event_digest'],state['professional_event_digest']])
                intent=WriteIntent(binding['clinic_id'],binding['calendar_id'],binding['professional_id'],
                    binding['unit_id'],claim['run_id']+':'+claim['operation_ref'],claim['operation_ref'],
                    'create',slot.start,slot.end)
                _require(epoch['epoch_id']=='v8epoch-'+identity[:32]
                    and claim['run_id']=='nia-v6-v7-epoch-'+identity[:24]
                    and claim['operation_ref']=='v8book-'+identity[:32]
                    and cfg['session_binding_hash']==current['binding_hash']
                    and (cfg['run_id'],cfg['operation_ref'],cfg.get('google_event_id'))==
                        (claim['run_id'],claim['operation_ref'],intent.event_id)
                    and claim['event_id']==intent.event_id
                    and state['booking']['event_id']==intent.event_id,'recovery_binding_mismatch')
                cur.execute("SELECT b.state,b.event_id,r.fence_state,r.relay_enabled "
                            "FROM nexus_v6_test.bookings b JOIN nexus_v6_test.runs r USING(run_id) "
                            "WHERE b.run_id=%s AND b.operation_ref=%s AND b.slot_id=%s "
                            "AND b.clinic_id=%s AND b.calendar_id=%s "
                            "AND r.clinic_id=b.clinic_id AND r.calendar_id=b.calendar_id FOR SHARE OF r,b",
                            (claim['run_id'],claim['operation_ref'],slot.slot_id,intent.clinic_id,intent.calendar_id))
                _require(cur.fetchone()==('CONFIRMED',intent.event_id,'CLOSED',False),'recovery_stop_unverified')
                cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE')",
                            (claim['run_id'],))
                _require(cur.fetchone()==(True,),'recovery_active_lease')
                rev=current['revision']
                # Keep the ordinary immutable origin contract: both preceding
                # facts must be in the same revision, no intervening mutation.
                cur.execute("SELECT event_kind,to_revision FROM nexus_v7_test.v8_session_events "
                            "WHERE session_id=%s AND event_ref IN (%s,%s)",
                            (sid,_hash([epoch['epoch_id'],'booking_verified']),
                             'epoch-result:'+_hash(dict(epoch_id=epoch['epoch_id'],phase='STOP_ATTEMPTED',
                                 policy_revision=epoch['policy_revision'],outcome=None))))
                _require(sorted(cur.fetchall())==[('BOOKING_RESULT',rev),('EPOCH_RECORDED',rev)],
                         'recovery_journal_unverified')
                cur.execute("UPDATE nexus_v7_test.v8_session_epochs SET phase='CLOSED',outcome_json=%s::jsonb,"
                            "updated_at=clock_timestamp() WHERE session_id=%s AND epoch_id=%s AND phase='STOP_ATTEMPTED'",
                            (_json('CONFIRMED'),sid,epoch['epoch_id']))
                _require(cur.rowcount==1,'recovery_epoch_changed')
                ref='epoch-result:'+_hash(dict(epoch_id=epoch['epoch_id'],phase='CLOSED',
                    policy_revision=epoch['policy_revision'],outcome='CONFIRMED'))
                store._event(cur,sid,ref,'EPOCH_RECORDED',rev,rev,
                    dict(epoch_id=epoch['epoch_id'],from_phase='STOP_ATTEMPTED',phase='CLOSED',
                         policy_revision=epoch['policy_revision'],outcome='CONFIRMED'))
                return {'status':'RECOVERED'},True
            return store._write(action).get('status','HOLD')
    except Exception:
        return 'HOLD'


def recover_interrupted_booking(store,provider,snapshot,*,resource_lock):
    """Resume only cleanup of an EXECUTE_ATTEMPTED booking with an exact
    legacy CONFIRMED receipt. No CREATE, lease or renewed approval.
    Each normal journal step is durable; a restart may resume cleanup.
    Positive Google readback is still required by reconcile_booking.
    Caller holds the attendance leader lock.
    """
    phase=snapshot.get('phase')
    claim=snapshot.get('state',{}).get('booking')
    if not isinstance(claim,dict) or (phase,claim.get('status')) not in (
            ('BOOKING','CLAIMED'),('HOLD','UNKNOWN')):
        return 'NOT_ELIGIBLE'
    try:
        sid=snapshot['session_id']
        epochs=[e for e in store.list_epochs(sid) if e['purpose']=='BOOKING']
        if len(epochs)!=1:
            return 'NOT_ELIGIBLE'
        epoch=epochs[0]
        if epoch['phase'] not in ('EXECUTE_ATTEMPTED','STOP_ATTEMPTED'):
            return 'NOT_ELIGIBLE'
        if phase=='BOOKING' and epoch['phase']!='EXECUTE_ATTEMPTED':
            return 'NOT_ELIGIBLE'
        if not callable(resource_lock):
            return 'HOLD'
        # Reuse the existing exact intent check, but do not mutate persisted
        # state until the real legacy receipt and journal have been checked.
        pending=dict(snapshot,phase='HOLD',state=dict(snapshot['state'],booking=dict(claim,status='UNKNOWN')))
        held=dict(epoch,phase='HOLD',outcome='PENDING_RECONCILIATION')
        intent,slot=_intent(pending,held)
        selected=next(s for s in snapshot['state']['options'] if s['slot_id']==snapshot['state']['selected_slot'])
        identity=_hash([sid,snapshot['binding_hash'],snapshot['generation'],selected,
            snapshot['state']['selection_event_digest'],snapshot['state']['confirmation_event_digest'],
            snapshot['state']['professional_event_digest']])
        if (epoch['epoch_id'],claim['run_id'],claim['operation_ref'])!=(
                'v8epoch-'+identity[:32],'nia-v6-v7-epoch-'+identity[:24],'v8book-'+identity[:32]):
            return 'HOLD'
        binding={k:snapshot[k] for k in ('clinic_id','calendar_id','professional_id','unit_id')}
        with resource_lock(binding) as acquired:
            if acquired is not True or not provider.matches(snapshot):
                return 'HOLD'
            with store.owner_transaction() as cur:
                current=store._session(cur,sid,locked=True)
                actual=store._booking(cur,sid)
                _require(current==snapshot and actual is not None
                    and actual['generation']==snapshot['generation']
                    and all(actual[k]==claim[k] for k in ('status','run_id','operation_ref','event_id','verified_at')),
                    'interrupted_claim_mismatch')
                _require(store._epoch(cur,sid,epoch['epoch_id'])==epoch,'interrupted_epoch_changed')
                cur.execute("SELECT b.state,b.event_id,r.fence_state,r.relay_enabled "
                            "FROM nexus_v6_test.bookings b JOIN nexus_v6_test.runs r USING(run_id) "
                            "WHERE b.run_id=%s AND b.operation_ref=%s AND b.slot_id=%s "
                            "AND b.clinic_id=%s AND b.calendar_id=%s "
                            "AND r.clinic_id=b.clinic_id AND r.calendar_id=b.calendar_id FOR SHARE OF r,b",
                            (claim['run_id'],claim['operation_ref'],slot.slot_id,intent.clinic_id,intent.calendar_id))
                row=cur.fetchone()
                _require(row is not None and row[:2]==('CONFIRMED',intent.event_id)
                         and row[2] in ('RUNNING','HOLD','CLOSED')
                         and (row[2]=='RUNNING' or row[3] is False),'interrupted_legacy_receipt_missing')
                cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE')",
                            (claim['run_id'],))
                _require(cur.fetchone()==(True,),'interrupted_active_lease')
                cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE calendar_id=%s "
                            "AND run_id<>%s AND fence_state<>'CLOSED')",(intent.calendar_id,claim['run_id']))
                _require(cur.fetchone()==(True,),'interrupted_other_run_active')
                cur.execute("SELECT event_kind,to_revision FROM nexus_v7_test.v8_session_events "
                            "WHERE session_id=%s AND event_ref=%s",
                            (sid,_hash([epoch['epoch_id'],'booking_claim' if phase=='BOOKING' else 'booking_unknown'])))
                _require(cur.fetchone()==('BOOKING_CLAIMED' if phase=='BOOKING' else 'BOOKING_RESULT',
                                           snapshot['revision']),'interrupted_claim_journal_missing')
                cur.execute("SELECT event_kind FROM nexus_v7_test.v8_session_events WHERE session_id=%s AND event_ref=%s",
                            (sid,'epoch-result:'+_hash(dict(epoch_id=epoch['epoch_id'],phase='EXECUTE_ATTEMPTED',
                                policy_revision=epoch['policy_revision'],outcome=None))))
                _require(cur.fetchone()==('EPOCH_RECORDED',),'interrupted_execution_journal_missing')
            if phase=='BOOKING':
                result=store.finish_booking_once(sid,outcome='PENDING_RECONCILIATION',
                    event_ref=_hash([epoch['epoch_id'],'booking_unknown']))
                if result.get('status') not in ('RECORDED','ALREADY_RECORDED'):
                    return 'HOLD'
            if epoch['phase']=='EXECUTE_ATTEMPTED':
                result=store.record_epoch(sid,epoch['epoch_id'],phase='STOP_ATTEMPTED',
                                          policy_revision=epoch['policy_revision'])
                if result.get('status') not in ('RECORDED','ALREADY_RECORDED'):
                    return 'HOLD'
            with store.owner_transaction() as cur:
                current=store._session(cur,sid,locked=True)
                cur.execute("SELECT clock_timestamp()")
                at=cur.fetchone()[0]
                cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events "
                            "WHERE session_id=%s AND event_kind='BOOKING_CLEANUP_ATTEMPT' "
                            "AND created_at>clock_timestamp()-interval '60 seconds')",(sid,))
                if cur.fetchone()!=(True,):
                    return 'HOLD'
                store._event(cur,sid,_hash([epoch['epoch_id'],'cleanup',at.isoformat()]),
                    'BOOKING_CLEANUP_ATTEMPT',current['revision'],current['revision'],
                    {'epoch_id':epoch['epoch_id']})
            if provider.stop(epoch['config']['legacy_config'],epoch['policy_revision'])!=CLOSED:
                # STOP is idempotent containment only. Leave the attempt
                # durable; do not start a new provider write or free the slot.
                return 'HOLD'
            result=store.record_epoch(sid,epoch['epoch_id'],phase='HOLD',
                policy_revision=epoch['policy_revision'],outcome='PENDING_RECONCILIATION')
            if result.get('status') in ('RECORDED','ALREADY_RECORDED'):
                print('V8_INTERRUPTED_BOOKING_CLEANUP_READY_READBACK',flush=True)
                return 'READY_READBACK'
            return 'HOLD'
    except Exception:
        return 'HOLD'
