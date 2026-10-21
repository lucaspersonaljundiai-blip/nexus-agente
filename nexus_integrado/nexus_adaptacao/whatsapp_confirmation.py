"""Explicit *second* signed WhatsApp button -> protected mock calendar booking.

LOCAL sandbox ONLY. A schedule-option click is NOT consent to finalize. The
confirming button must be a separate signed event tied to a prepared mock
confirmation prompt, the same pseudonymous recipient and the immutable choice.
No HTTP routes, credentials, phone numbers, real calendar writes or messages.

Only NEW appointments use BookingBridge. Moving an existing appointment must
use AdvanceBridge in a separately reviewed workflow; it is never silently
converted to a booking. The two SQLite stores are coordinated by the tested
BookingBridge saga; an uncertain outcome never becomes a false confirmation.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields
from .booking_bridge import BookingBridge, BridgeRejected
from .durable_agenda import DurableAgenda
from .operational_safety import assert_running_in_transaction
from .rules import _ensure_aware
from .whatsapp_replies import WhatsAppReplySandbox, _INBOUND, _OUTBOUND, _SENDER, _MAX_BYTES

_CONFIRM = re.compile(r'mock\.confirm\.[0-9a-f]{32}\Z')


class WhatsAppConfirmationSandbox:
    """Two distinct signed clicks, preserving identity and intent across crashes."""

    def __init__(self, db_path, clinic_id, *, phone_number_id, app_secret, bridge):
        if type(bridge) is not BookingBridge:
            raise TypeError('An explicit mock-only BookingBridge is required')
        self.replies = WhatsAppReplySandbox(db_path, clinic_id,
            phone_number_id=phone_number_id, app_secret=app_secret)
        self.path = self.replies.path
        self.clinic = self.replies.clinic
        self.phone = self.replies.phone
        self.secret = app_secret
        self.bridge = bridge
        if bridge.clinic != self.clinic or bridge.path != self.path:
            raise PermissionError('Booking bridge clinic/database mismatch')

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_confirmation_prompts (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
            confirmation_context TEXT NOT NULL, selected_slot_id TEXT NOT NULL,
            sender_digest TEXT NOT NULL, expires_at TEXT NOT NULL,
            issued_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,offer_id), UNIQUE(clinic_id,confirmation_context))''')
        # Existing offline databases can have prompts without issuance evidence.
        # Their legacy rows stay NULL and are *not* backfilled from expiry:
        # an inferred timestamp would wrongly authorize a stale click.
        columns = {row[1] for row in db.execute(
            'PRAGMA table_info(whatsapp_mock_confirmation_prompts)')}
        if 'issued_at' not in columns:
            db.execute('''ALTER TABLE whatsapp_mock_confirmation_prompts
                ADD COLUMN issued_at TEXT''')
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_confirmation_intents (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
            inbound_id TEXT NOT NULL, request_id TEXT NOT NULL,
            payload_digest TEXT NOT NULL, accepted_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,offer_id), UNIQUE(clinic_id,inbound_id),
            UNIQUE(clinic_id,request_id))''')

    def _context(self, offer_id, outbound, slot_id):
        s='\0'.join(('confirm-context',self.clinic,self.phone,offer_id,outbound,slot_id))
        return 'mock.wamid.'+hmac.new(self.secret,s.encode(),hashlib.sha256).hexdigest()[:32]

    def _button(self, offer_id, context, slot_id):
        s='\0'.join(('confirm-button',self.clinic,self.phone,offer_id,context,slot_id))
        return 'mock.confirm.'+hmac.new(self.secret,s.encode(),hashlib.sha256).hexdigest()[:32]

    def _request_id(self, offer_id):
        # Stable across duplicate inbound events and restarts; never trust a
        # request id supplied by a webhook sender.
        s='\0'.join(('confirmed-explicitly',self.clinic,self.phone,offer_id))
        return 'wa-confirm-'+hashlib.sha256(s.encode()).hexdigest()[:40]

    def prepare_prompt(self, offer_id: str, *, now: datetime) -> dict:
        """Register a fictitious confirmation prompt; does NOT send it.

        Preparation is intentionally forbidden on an advancement offer.
        """
        _ensure_aware(now)
        agenda=DurableAgenda.open(self.path,self.clinic)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            db=agenda.lock.db
            self._bootstrap(db)
            self.replies._bootstrap(db)
            self.replies.status._bootstrap(db)
            selection=db.execute('''SELECT slot_id,outbound_id FROM whatsapp_mock_selections
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            recipient=db.execute('''SELECT sender_digest,outbound_id FROM whatsapp_mock_recipients
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            offer=agenda.offers.get(offer_id)
            patient=agenda.patients.get(offer.patient_token) if offer else None
            if (not selection or not recipient or selection[1]!=recipient[1]
                    or not offer or offer.status!='pending' or now>=offer.expires_at
                    or offer.original_booking_id is not None
                    or not patient or not patient.contact_authorized
                    or not patient.waiting_for_new_appointment
                    or agenda._active_booking(offer.patient_token)
                    or selection[0] not in {s.slot_id for s in agenda._eligible_slots(offer.patient_token,now=now)}
                    or agenda.slots.get(selection[0])!=offer.slot_snapshots.get(selection[0])):
                raise ValueError('Cannot prepare an eligible NEW-appointment confirmation')
            context=self._context(offer_id,selection[1],selection[0])
            prior=db.execute('''SELECT confirmation_context,selected_slot_id,sender_digest,expires_at,issued_at
                FROM whatsapp_mock_confirmation_prompts WHERE clinic_id=? AND offer_id=?''',
                (self.clinic,offer_id)).fetchone()
            if prior:
                if prior[:3]!=(context,selection[0],recipient[0]):
                    raise PermissionError('Mock confirmation prompt changed')
                if prior[4] is None:
                    raise PermissionError('Legacy prompt lacks verified issuance; refresh')
                issued=datetime.fromisoformat(prior[4])
                expires=datetime.fromisoformat(prior[3])
                if now < issued or now >= expires:
                    raise ValueError('Confirmation prompt outside issuance window')
            else:
                expires=min(now+timedelta(minutes=10),offer.expires_at)
                db.execute('''INSERT INTO whatsapp_mock_confirmation_prompts
                    (clinic_id,offer_id,confirmation_context,selected_slot_id,
                     sender_digest,expires_at,issued_at) VALUES (?,?,?,?,?,?,?)''',
                    (self.clinic,offer_id,context,selection[0],
                     recipient[0],expires.isoformat(),now.isoformat()))
            return {'status':'mock_confirmation_prompt_prepared','mock_context_id':context,
                    'expires_at':expires.isoformat(),'messages_sent':0,'demo_only':True}

    def signed_confirmation_fixture(self, *, offer_id: str, sender: str,
                                    inbound_id: str, timestamp: int) -> tuple[bytes,str]:
        """Generate a signed SECOND click solely for deterministic tests."""
        self.replies._sender_digest(sender)
        if not isinstance(inbound_id,str) or not _INBOUND.fullmatch(inbound_id):
            raise ValueError('Invalid mock confirmation inbound ID')
        if type(timestamp) is not int or timestamp <= 0:
            raise ValueError('Invalid mock callback timestamp')
        agenda=DurableAgenda.open(self.path,self.clinic)
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            row=agenda.lock.db.execute('''SELECT confirmation_context,selected_slot_id
                FROM whatsapp_mock_confirmation_prompts WHERE clinic_id=? AND offer_id=?''',
                (self.clinic,offer_id)).fetchone()
            if row is None:
                raise LookupError('No prepared confirmation prompt')
        context,slot_id=row
        body={'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':{'messaging_product':'whatsapp',
             'metadata':{'phone_number_id':self.phone},'messages':[
                 {'from':sender,'id':inbound_id,'timestamp':str(timestamp),
                  'type':'interactive','context':{'id':context},
                  'interactive':{'type':'button_reply',
                                 'button_reply':{'id':self._button(offer_id,context,slot_id)}}}
             ]}}]}]}
        raw=json.dumps(body,separators=(',',':'),sort_keys=True).encode('utf-8')
        return raw,'sha256='+hmac.new(self.secret,raw,hashlib.sha256).hexdigest()

    def receive_confirmation_fixture(self, raw: bytes, signature: str, *,
                                     now: datetime, interrupt_at=None) -> dict:
        """Signed explicit intent; then protected mock bridge outside local lock.

        An interrupted saga can resume with the SAME confirmation payload.
        No timeout, stale event, mismatched sender, altered option or original
        advancement can create a new-appointment confirmation.
        """
        _ensure_aware(now)
        if not isinstance(raw,bytes) or not 0<len(raw)<=_MAX_BYTES:
            raise ValueError('Invalid mock webhook size')
        self.replies.status.verify_signature(raw,signature)
        try:
            payload=json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
            if payload.get('object')!='whatsapp_business_account':
                raise ValueError('Wrong webhook object')
            entries=payload['entry']
            if type(entries) is not list or len(entries)!=1:
                raise ValueError('Expected one mock entry')
            changes=entries[0]['changes']
            if type(changes) is not list or len(changes)!=1 or changes[0]['field']!='messages':
                raise ValueError('Expected one mock change')
            value=changes[0]['value']
            if ('contacts' in value or 'statuses' in value
                    or value['messaging_product']!='whatsapp'
                    or value['metadata']['phone_number_id']!=self.phone):
                raise PermissionError('Unexpected mock callback channel')
            messages=value['messages']
            if type(messages) is not list or len(messages)!=1:
                raise ValueError('Expected one mock confirmation click')
            msg=messages[0]
            sender,inbound,stamp=msg['from'],msg['id'],msg['timestamp']
            sender_digest=self.replies._sender_digest(sender)
            if not isinstance(inbound,str) or not _INBOUND.fullmatch(inbound):
                raise ValueError('Invalid mock callback ID')
            if not isinstance(stamp,str) or not re.fullmatch(r'[0-9]{10}',stamp):
                raise ValueError('Invalid mock timestamp')
            if int(stamp)<int(now.timestamp())-72*3600 or int(stamp)>int(now.timestamp())+300:
                raise ValueError('Mock confirmation callback timestamp outside window')
            if msg['type']!='interactive' or msg['interactive']['type']!='button_reply':
                raise ValueError('Only mock confirmation button accepted')
            context=msg['context']['id']
            button=msg['interactive']['button_reply']['id']
            if not isinstance(context,str) or not _OUTBOUND.fullmatch(context):
                raise ValueError('Invalid mock context')
            if not isinstance(button,str) or not _CONFIRM.fullmatch(button):
                raise ValueError('Invalid mock confirmation button')
        except (KeyError,IndexError,TypeError,AttributeError,UnicodeDecodeError,
                json.JSONDecodeError) as exc:
            raise ValueError('Malformed signed confirmation fixture') from exc
        digest=hashlib.sha256(('\0'.join((sender_digest,context,button))).encode()).hexdigest()
        agenda=DurableAgenda.open(self.path,self.clinic)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            db=agenda.lock.db
            self._bootstrap(db)
            row=db.execute('''SELECT offer_id,selected_slot_id,sender_digest,expires_at,issued_at
                FROM whatsapp_mock_confirmation_prompts
                WHERE clinic_id=? AND confirmation_context=?''',
                (self.clinic,context)).fetchone()
            if not row or not hmac.compare_digest(row[2],sender_digest):
                raise PermissionError('Unknown prompt or sender mismatch')
            offer_id,slot_id,_,expires_at,issued_at=row
            if not hmac.compare_digest(self._button(offer_id,context,slot_id),button):
                raise PermissionError('Confirmation button does not match prompt')
            prior=db.execute('''SELECT inbound_id,request_id,payload_digest
                FROM whatsapp_mock_confirmation_intents WHERE clinic_id=? AND offer_id=?''',
                (self.clinic,offer_id)).fetchone()
            if prior:
                if prior[0]!=inbound or not hmac.compare_digest(prior[2],digest):
                    raise ValueError('Offer already has a different confirmation intent')
                request_id=prior[1]
            else:
                # A valid Meta HMAC authenticates the envelope, not a click's
                # chronology. A previously sent signed callback must not be
                # reinterpreted as acceptance of a confirmation prompt that
                # did not exist when that callback was timestamped.
                if issued_at is None:
                    raise PermissionError('Legacy confirmation prompt lacks issuance evidence')
                issued=datetime.fromisoformat(issued_at)
                expires=datetime.fromisoformat(expires_at)
                event_second=int(stamp)
                if (now < issued or now >= expires or
                        event_second < int(issued.timestamp()) or
                        event_second >= int(expires.timestamp())):
                    raise ValueError('Confirmation click outside prompt lifetime')
                offer=agenda.offers.get(offer_id)
                patient=agenda.patients.get(offer.patient_token) if offer else None
                selection=db.execute('''SELECT slot_id,outbound_id FROM whatsapp_mock_selections
                    WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
                recipient=db.execute('''SELECT sender_digest,outbound_id FROM whatsapp_mock_recipients
                    WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
                if (not offer or offer.status!='pending' or now>=offer.expires_at
                        or offer.original_booking_id is not None
                        or not patient or not patient.contact_authorized
                        or not patient.waiting_for_new_appointment
                        or agenda._active_booking(offer.patient_token)
                        or not selection or selection[0]!=slot_id or not recipient
                        or selection[1]!=recipient[1]
                        or not hmac.compare_digest(recipient[0],sender_digest)
                        or agenda.slots.get(slot_id)!=offer.slot_snapshots.get(slot_id)
                        or slot_id not in {s.slot_id for s in agenda._eligible_slots(offer.patient_token,now=now)}):
                    raise BridgeRejected('Confirmation invalid; refresh available options')
                request_id=self._request_id(offer_id)
                existing=db.execute('''SELECT offer_id FROM whatsapp_mock_confirmation_intents
                    WHERE clinic_id=? AND inbound_id=?''',(self.clinic,inbound)).fetchone()
                if existing:
                    raise ValueError('Incoming mock confirmation ID already used')
                db.execute('''INSERT INTO whatsapp_mock_confirmation_intents VALUES (?,?,?,?,?,?)''',
                           (self.clinic,offer_id,inbound,request_id,digest,now.isoformat()))
        # No external write or other DB connection while holding local lock.
        # If a provider result is ambiguous, the durable saga retains its hold.
        try:
            progress=self.bridge.status(request_id)
        except LookupError:
            progress=self.bridge.request(offer_id,slot_id,request_id,now=now)
        if progress.status=='requested':
            progress=self.bridge.stage(offer_id,slot_id,request_id,now=now)
        if progress.status=='pending_external':
            progress=self.bridge.process(request_id,interrupt_at=interrupt_at)
        return {'status':progress.status,'request_id':request_id,
                'mock_booking_id':progress.booking_id,
                'review_required':progress.status=='review_required',
                'confirmed_in_mock':progress.status=='confirmed',
                'google_written':False,'messages_sent':0,'demo_only':True}
