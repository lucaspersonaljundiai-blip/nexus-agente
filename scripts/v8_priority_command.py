"""Explicit clinician waitlist ranking via an authenticated Meta text command.

Only the configured professional sender on the configured clinic phone is
authorized. A message cannot diagnose, create a booking, or extend consent.
The private worker verifies the signed envelope again and binds the decision
to an existing waitlist session. No raw patient text is copied into ranking.
"""
import json
import re
from datetime import timedelta
from .v8_session_flow import instant
from .v8_session_protocol import inspect_incoming
from .v8_booking_changes import PROTECTED_SESSION

_PATTERN=re.compile(r'NEXUS PRIORIDADE ([A-Za-z0-9][A-Za-z0-9_.:-]{0,255}) ([123])\Z')
COMMAND_TTL=timedelta(minutes=5)


def parse_priority(raw):
    """(is_command, parsed command or None); call only after Meta auth."""
    value=json.loads(raw)['entry'][0]['changes'][0]['value']
    messages=value.get('messages',[])
    if len(messages)!=1 or messages[0].get('type')!='text':
        return False,None
    body=messages[0]['text']['body'].strip()
    if not body.upper().startswith('NEXUS PRIORIDADE'):
        return False,None
    match=_PATTERN.fullmatch(body)
    return True,(match.group(1),int(match.group(2))) if match else None


def apply_priority(waitlist,raw,signature,*,app_secret,digest_key,clock,authority):
    """Private mailbox consumer. The signed event digest is the decision ID."""
    if not authority() or not waitlist.authority():
        return 'DENIED'
    from .v8_multi_ingress import verified_sender
    clinic=waitlist.binding['clinic_id']
    try:
        sender=verified_sender(raw,signature,app_secret=app_secret,clinic_id=clinic,phone_id=waitlist.phone_id)
        if sender!=waitlist.professional_sender:
            return 'DENIED'
        at=clock()
        event=inspect_incoming(raw,signature,app_secret=app_secret,digest_key=digest_key,
            clinic_id=clinic,phone_id=waitlist.phone_id,sender=sender,now=at)
        command,parsed=parse_priority(raw)
        if not command or parsed is None:
            return 'DENIED'
        sid,level=parsed
        if sid==PROTECTED_SESSION:
            return 'DENIED'
        # A previously committed decision may be acknowledged even after a
        # restart or a phase change. It never extends the original expiry.
        with waitlist.store.owner_transaction() as cur:
            cur.execute("SELECT p.urgency_level FROM nexus_v7_test.v8_waitlist_priority p "
                        "JOIN nexus_v7_test.v8_session_sessions s USING(session_id) "
                        "WHERE p.session_id=%s AND p.decision_ref=%s AND p.binding_hash=s.binding_hash "
                        "AND s.clinic_id=%s AND s.calendar_id=%s AND s.binding_json->>'phone_id'=%s "
                        "AND s.binding_json->>'professional_sender'=%s "
                        "AND s.binding_json->>'professional_id'=%s AND s.binding_json->>'unit_id'=%s",
                        (sid,event['event_digest'],clinic,waitlist.binding['calendar_id'],waitlist.phone_id,
                         sender,waitlist.binding['professional_id'],waitlist.binding['unit_id']))
            recorded=cur.fetchone()
        if recorded is not None:
            return 'ALREADY_RECORDED' if recorded==(level,) else 'DENIED'
        if not timedelta(0)<=at-event['timestamp']<=COMMAND_TTL:
            return 'DENIED'
        snapshot=waitlist.store.snapshot(sid)
        if snapshot is None or snapshot['patient_sender']==sender:
            return 'DENIED'
        review=getattr(waitlist,'review',None)
        if review is not None and review.blocked(dict(kind='SESSION',id=sid)):
            return 'DENIED'
        deadline=min(instant(snapshot['expires_at']),event['timestamp']+timedelta(hours=24))
        return waitlist.record_priority(sid,urgency_level=level,decision_ref=event['event_digest'],
            expires_at=deadline,operator_authority=lambda: authority() and waitlist.authority()
                and timedelta(0)<=clock()-event['timestamp']<=COMMAND_TTL)
    except (PermissionError,ValueError,KeyError,TypeError):
        return 'DENIED'
