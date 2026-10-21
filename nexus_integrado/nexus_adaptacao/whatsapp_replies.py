"""Signed, single-click WhatsApp *fixtures*, with no external transport.

Converts an interactive reply into a durable **unconfirmed selection** only.
No local/external booking is created. A separate protected booking/advance saga
must revalidate the calendar and receive explicit patient confirmation before
it may confirm. The sandbox accepts only mock sender IDs, not phone numbers.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields
from .durable_agenda import DurableAgenda
from .operational_safety import assert_running_in_transaction
from .rules import _ensure_aware
from .whatsapp_sandbox import WhatsAppSandbox

_SENDER = re.compile(r'mock\.sender\.[a-z0-9-]{1,48}\Z')
_INBOUND = re.compile(r'mock\.inbound\.[0-9a-f]{32}\Z')
_OPTION = re.compile(r'mock\.option\.[0-9a-f]{32}\Z')
_OUTBOUND = re.compile(r'mock\.wamid\.[0-9a-f]{32}\Z')
_MAX_BYTES = 64 * 1024


class WhatsAppReplySandbox:
    """Prototype-only webhook intake for one configured clinic/channel.

    The provider's HMAC attests the fixture, NOT the real-world identity of a
    patient. `bind_sender` is an explicit mock recipient provisioning step.
    No public HTTP endpoint is provided; production cannot reuse this adapter.
    """

    def __init__(self, db_path, clinic_id, *, phone_number_id, app_secret):
        self.status = WhatsAppSandbox(db_path, clinic_id, phone_number_id=phone_number_id,
                                      app_secret=app_secret)
        self.path = self.status.db_path
        self.clinic = self.status.clinic_id
        self.phone = self.status.phone_number_id
        self._secret = app_secret

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_recipients (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
            outbound_id TEXT NOT NULL, sender_digest TEXT NOT NULL,
            PRIMARY KEY(clinic_id,offer_id), UNIQUE(clinic_id,outbound_id))''')
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_selections (
            clinic_id TEXT NOT NULL, inbound_id TEXT NOT NULL,
            offer_id TEXT NOT NULL, outbound_id TEXT NOT NULL,
            slot_id TEXT NOT NULL, message_digest TEXT NOT NULL,
            selected_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,inbound_id), UNIQUE(clinic_id,offer_id))''')

    def _sender_digest(self, sender):
        if not isinstance(sender, str) or not _SENDER.fullmatch(sender):
            raise ValueError('Only pseudonymous mock sender references supported')
        return hmac.new(self._secret, ('sender\0' + self.clinic + '\0' + sender).encode(),
                        hashlib.sha256).hexdigest()

    def bind_sender(self, offer_id: str, sender: str, *, now: datetime) -> dict:
        """Tie a single *mock* sender to an already acknowledged, consented offer."""
        _ensure_aware(now)
        digest = self._sender_digest(sender)
        if not isinstance(offer_id, str) or not offer_id or len(offer_id) > 128:
            raise ValueError('Invalid offer reference')
        agenda = DurableAgenda.open(self.path, self.clinic)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            db = agenda.lock.db
            self._bootstrap(db)
            self.status._bootstrap(db)
            row = db.execute('''SELECT provider_message_id,channel_id FROM
                whatsapp_mock_handoffs WHERE clinic_id=? AND offer_id=?''',
                (self.clinic, offer_id)).fetchone()
            offer = agenda.offers.get(offer_id)
            patient = agenda.patients.get(offer.patient_token) if offer else None
            if (not row or row[1] != self.phone or not offer or offer.status != 'pending'
                    or now >= offer.expires_at or not patient or not patient.contact_authorized):
                raise ValueError('No active, consented mock handoff')
            prior = db.execute('''SELECT outbound_id,sender_digest FROM whatsapp_mock_recipients
                WHERE clinic_id=? AND offer_id=?''', (self.clinic,offer_id)).fetchone()
            if prior:
                if prior != (row[0], digest):
                    raise PermissionError('Mock recipient binding cannot change')
                return {'bound': True, 'already_bound': True, 'demo_only': True}
            db.execute('''INSERT INTO whatsapp_mock_recipients VALUES (?,?,?,?)''',
                       (self.clinic, offer_id, row[0], digest))
            return {'bound': True, 'already_bound': False, 'demo_only': True}

    def option_id(self, offer_id: str, slot_id: str) -> str:
        """Opaque option IDs, never raw slot numbers in provider callbacks."""
        agenda = DurableAgenda.open(self.path, self.clinic)
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            row = agenda.lock.db.execute('''SELECT outbound_id FROM whatsapp_mock_recipients
                WHERE clinic_id=? AND offer_id=?''', (self.clinic,offer_id)).fetchone()
            offer = agenda.offers.get(offer_id)
            if not row or not offer or slot_id not in offer.option_ids:
                raise LookupError('No published option for this mock handoff')
            token = self._option_id(row[0],offer_id,slot_id)
            return token

    def _option_id(self, outbound_id, offer_id, slot_id):
        payload = '\0'.join(('option',self.clinic,self.phone,outbound_id,offer_id,slot_id))
        digest = hmac.new(self._secret,payload.encode('utf-8'),hashlib.sha256).hexdigest()[:32]
        return 'mock.option.' + digest

    def signed_button_fixture(self, *, offer_id: str, slot_id: str, sender: str,
                              inbound_id: str, timestamp: int) -> tuple[bytes,str]:
        """Build a *local* signed interactive button_reply fixture."""
        self._sender_digest(sender)
        if not isinstance(inbound_id,str) or not _INBOUND.fullmatch(inbound_id):
            raise ValueError('Invalid mock inbound ID')
        if type(timestamp) is not int or timestamp <= 0:
            raise ValueError('Invalid timestamp')
        agenda = DurableAgenda.open(self.path,self.clinic)
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            row=agenda.lock.db.execute('''SELECT outbound_id FROM whatsapp_mock_recipients
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            if not row:
                raise LookupError('Unbound mock offer')
            outbound = row[0]
        token=self.option_id(offer_id,slot_id)
        document={'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':{
                'messaging_product':'whatsapp',
                'metadata':{'phone_number_id':self.phone},
                'messages':[{'from':sender,'id':inbound_id,'timestamp':str(timestamp),
                             'type':'interactive','context':{'id':outbound},
                             'interactive':{'type':'button_reply','button_reply':{'id':token}}}]
            }}]}]}
        raw=json.dumps(document,separators=(',',':'),sort_keys=True).encode('utf-8')
        signature='sha256='+hmac.new(self._secret,raw,hashlib.sha256).hexdigest()
        return raw,signature

    def receive_button_fixture(self, raw: bytes, signature: str, *, now: datetime) -> dict:
        """Verify & record **one** click atomically, never confirm a booking.

        No caller-provided patient or slot ID is trusted. The offer is resolved
        through the sent mock message, bound sender, and HMAC option token.
        A replay cannot trigger another selection or change which option won.
        """
        _ensure_aware(now)
        if not isinstance(raw,bytes) or not 0 < len(raw) <= _MAX_BYTES:
            raise ValueError('Invalid webhook size')
        self.status.verify_signature(raw,signature)
        try:
            document=json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
            if document.get('object')!='whatsapp_business_account':
                raise ValueError('Unexpected webhook object')
            entries=document['entry']
            if type(entries) is not list or len(entries)!=1:
                raise ValueError('Exactly one mock entry required')
            changes=entries[0]['changes']
            if type(changes) is not list or len(changes)!=1:
                raise ValueError('Exactly one mock change required')
            change=changes[0]
            if change['field']!='messages':
                raise ValueError('Wrong webhook change')
            value=change['value']
            if (value['messaging_product']!='whatsapp' or
                    value['metadata']['phone_number_id']!=self.phone):
                raise PermissionError('Wrong clinic channel')
            if 'statuses' in value or 'contacts' in value:
                raise ValueError('Mixed/identity-bearing mock webhook forbidden')
            messages=value['messages']
            if type(messages) is not list or len(messages)!=1:
                raise ValueError('Exactly one mock reply required')
            msg=messages[0]
            sender,msg_id,ts=msg['from'],msg['id'],msg['timestamp']
            sender_digest=self._sender_digest(sender)
            if not isinstance(msg_id,str) or not _INBOUND.fullmatch(msg_id):
                raise ValueError('Non-mock inbound ID')
            if not isinstance(ts,str) or not re.fullmatch(r'[0-9]{10}',ts):
                raise ValueError('Invalid mock timestamp')
            if int(ts)<int(now.timestamp())-72*3600 or int(ts)>int(now.timestamp())+300:
                raise ValueError('Mock callback outside timestamp window')
            if msg['type']!='interactive' or msg['interactive']['type']!='button_reply':
                raise ValueError('Only a one-click button reply is supported')
            outbound=msg['context']['id']
            button=msg['interactive']['button_reply']['id']
            if (not isinstance(outbound,str) or not _OUTBOUND.fullmatch(outbound) or
                    not isinstance(button,str) or not _OPTION.fullmatch(button)):
                raise ValueError('Invalid mock context or button')
        except (KeyError,IndexError,TypeError,AttributeError,UnicodeDecodeError,
                json.JSONDecodeError) as exc:
            raise ValueError('Invalid signed mock interactive payload') from exc
        fingerprint=hashlib.sha256(('\0'.join((sender_digest,outbound,button))).encode()).hexdigest()
        agenda=DurableAgenda.open(self.path,self.clinic)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            db=agenda.lock.db
            self._bootstrap(db)
            self.status._bootstrap(db)
            existing=db.execute('''SELECT offer_id,slot_id,message_digest FROM whatsapp_mock_selections
                WHERE clinic_id=? AND inbound_id=?''',(self.clinic,msg_id)).fetchone()
            if existing:
                if not hmac.compare_digest(existing[2],fingerprint):
                    raise ValueError('Mock incoming ID collision')
                return {'status':'recorded_previously','offer_id':existing[0],
                        'selected_slot_id':existing[1],'needs_revalidation':True,
                        'bookings_confirmed':0,'messages_sent':0,'demo_only':True}
            row=db.execute('''SELECT r.offer_id,r.sender_digest,h.channel_id
                FROM whatsapp_mock_recipients r JOIN whatsapp_mock_handoffs h
                ON h.clinic_id=r.clinic_id AND h.offer_id=r.offer_id
                WHERE r.clinic_id=? AND r.outbound_id=?''',(self.clinic,outbound)).fetchone()
            if not row or row[2]!=self.phone or not hmac.compare_digest(row[1],sender_digest):
                raise PermissionError('Unbound or mismatched mock sender')
            offer_id=row[0]
            offer=agenda.offers.get(offer_id)
            patient=agenda.patients.get(offer.patient_token) if offer else None
            if not offer or not patient or not patient.contact_authorized:
                raise ValueError('Unknown or non-consented offer')
            # Only a slot offered in THIS outbound message can yield its token.
            selected=next((slot for slot in offer.option_ids
                           if hmac.compare_digest(self._option_id(outbound,offer_id,slot),button)),None)
            if selected is None:
                raise ValueError('Button not from this offer')
            prior=db.execute('''SELECT inbound_id,slot_id FROM whatsapp_mock_selections
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            if prior:
                raise ValueError('A different click has already selected this offer')
            if offer.status!='pending' or now>=offer.expires_at:
                raise ValueError('Mock offer no longer pending')
            current=agenda._active_booking(offer.patient_token)
            if ((current.booking_id if current else None)!=offer.original_booking_id or
                    (current.slot_id if current else None)!=offer.original_slot_id or
                    agenda.slots.get(selected)!=offer.slot_snapshots.get(selected) or
                    selected not in {s.slot_id for s in agenda._eligible_slots(offer.patient_token,now=now)}):
                # Invalidates stale menu under the same SQLite transaction.
                offer.status='stale'
                return {'status':'stale','offer_id':offer_id,'selected_slot_id':None,
                        'bookings_confirmed':0,'messages_sent':0,'demo_only':True}
            db.execute('''INSERT INTO whatsapp_mock_selections VALUES (?,?,?,?,?,?,?)''',
                       (self.clinic,msg_id,offer_id,outbound,selected,fingerprint,now.isoformat()))
            return {'status':'awaiting_explicit_confirmation','offer_id':offer_id,
                    'selected_slot_id':selected,'needs_revalidation':True,
                    'bookings_confirmed':0,'messages_sent':0,'demo_only':True}
