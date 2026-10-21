"""Fail-closed WhatsApp Cloud API *sandbox boundary* for NEXUS.

This module DOES NOT connect to Meta, send messages, process patient replies or
claim production readiness. It rehearses the transaction around a preflighted
outbox handoff and accepts signed, status-only webhook fixtures for known mock
message IDs. No phone numbers, names, message bodies or medical data are saved.

Real dispatch needs Meta credentials and HTTPS, a durable send-intent protocol,
distributed fencing/idempotency, and explicit clinic/patient authorization.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields
from .cascade_outbox import CascadeOutbox
from .durable_agenda import DurableAgenda
from .operational_safety import assert_running_in_transaction
from .rules import _ensure_aware

_PHONE_ID = re.compile(r'[0-9]{5,32}\Z')
_MOCK_ID = re.compile(r'mock\.wamid\.[0-9a-f]{32}\Z')
_SIGNATURE = re.compile(r'sha256=([0-9a-f]{64})\Z')
_ALLOWED = {'sent': 1, 'delivered': 2, 'read': 3}
_MAX_BYTES = 64 * 1024
_MAX_STATUSES = 50


class WhatsAppSandbox:
    """One-clinic adapter. Secret never persisted, fixtures never leave the host.

    `app_secret` is mandatory to simulate Meta's X-Hub-Signature-256. Configure
    independently for each clinic; do not store the secret in the SQLite file.
    A signed callback is only proof of fixture integrity in this sandbox.
    """

    def __init__(self, db_path, clinic_id: str, *, phone_number_id: str, app_secret: bytes):
        if (not isinstance(clinic_id, str) or not clinic_id or len(clinic_id) > 128):
            raise ValueError('Invalid clinic ID')
        if not isinstance(phone_number_id, str) or not _PHONE_ID.fullmatch(phone_number_id):
            raise ValueError('Invalid WhatsApp phone number ID')
        if not isinstance(app_secret, bytes) or len(app_secret) < 32:
            raise ValueError('Sandbox app secret must have 32+ bytes')
        self.db_path = str(db_path)
        self.clinic_id = clinic_id
        self.phone_number_id = phone_number_id
        self._app_secret = app_secret
        # Fail closed if the clinic was not provisioned. No DB files created.
        DurableAgenda.open(self.db_path, clinic_id)

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_handoffs (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
            provider_message_id TEXT NOT NULL, claim_digest TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('mock_handoff','sent','delivered','read','failed')),
            state_timestamp INTEGER, recorded_at TEXT NOT NULL,
            PRIMARY KEY (clinic_id,offer_id),
            UNIQUE (clinic_id,provider_message_id))''')
        db.execute('''CREATE TABLE IF NOT EXISTS whatsapp_mock_receipts (
            clinic_id TEXT NOT NULL, provider_message_id TEXT NOT NULL,
            delivery_status TEXT NOT NULL, event_timestamp INTEGER NOT NULL,
            PRIMARY KEY (clinic_id,provider_message_id,delivery_status,event_timestamp))''')

    def mock_handoff(self, *, offer_id: str, claim_token: str, now: datetime) -> dict:
        """Simulate a provider acceptance: nothing is sent externally.

        A replay with the same claim returns the same fake ID. An old lease,
        mismatched clinic, pause or revoked consent cannot create a handoff.
        """
        _ensure_aware(now)
        if not isinstance(offer_id, str) or not 0 < len(offer_id) <= 128:
            raise ValueError('Invalid offer ID')
        if not isinstance(claim_token, str) or not 0 < len(claim_token) <= 256:
            raise ValueError('Invalid claim token')
        agenda = DurableAgenda.open(self.db_path, self.clinic_id)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            db = agenda.lock.db
            self._bootstrap(db)
            claim_digest = hashlib.sha256(claim_token.encode('utf-8')).hexdigest()
            existing = db.execute('''SELECT provider_message_id,claim_digest,channel_id
                FROM whatsapp_mock_handoffs WHERE clinic_id=? AND offer_id=?''',
                (self.clinic_id, offer_id)).fetchone()
            if existing:
                if (not hmac.compare_digest(existing[1], claim_digest)
                        or existing[2] != self.phone_number_id):
                    raise ValueError('Superseded mock handoff')
                return self._mock_result(existing[0], already_recorded=True)
            outbox = CascadeOutbox(agenda)
            outbox.preflight(offer_id, claim_token, now=now)
            # A random-ish but stable *fake* id scoped to this clinic and lease.
            fingerprint = hashlib.sha256((self.clinic_id + '\0' + offer_id + '\0' +
                                          claim_token).encode('utf-8')).hexdigest()[:32]
            mock_id = 'mock.wamid.' + fingerprint
            db.execute('''INSERT INTO whatsapp_mock_handoffs
                (clinic_id,offer_id,provider_message_id,claim_digest,channel_id,
                 state,state_timestamp,recorded_at)
                VALUES (?,?,?,?,?,'mock_handoff',NULL,?)''',
                (self.clinic_id, offer_id, mock_id, claim_digest,
                 self.phone_number_id, now.isoformat()))
            # Atomic with this fake record. Means handoff simulation, NOT sent.
            outbox.acknowledge(offer_id, claim_token, now=now)
            return self._mock_result(mock_id, already_recorded=False)

    @staticmethod
    def _mock_result(mock_id: str, *, already_recorded: bool) -> dict:
        return {'mock_message_id': mock_id, 'status': 'local_mock_handoff',
                'already_recorded': already_recorded, 'messages_sent': 0,
                'external_provider_called': False, 'demo_only': True}

    def verify_signature(self, raw_body: bytes, signature: str) -> None:
        """Strict HMAC-SHA256 over the ORIGINAL raw bytes, constant-time compare."""
        if not isinstance(raw_body, bytes) or not 0 < len(raw_body) <= _MAX_BYTES:
            raise ValueError('Invalid webhook body size')
        if not isinstance(signature, str) or not _SIGNATURE.fullmatch(signature):
            raise PermissionError('Invalid webhook signature')
        expected = hmac.new(self._app_secret, raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature[7:]):
            raise PermissionError('Invalid webhook signature')

    def signed_status_fixture(self, *, mock_message_id: str, status: str,
                              timestamp: int) -> tuple[bytes, str]:
        """Produce a signed local test fixture. NEVER use for production events."""
        if not isinstance(mock_message_id, str) or not _MOCK_ID.fullmatch(mock_message_id):
            raise ValueError('Invalid mock ID')
        if status not in ('sent','delivered','read','failed'):
            raise ValueError('Invalid status')
        if type(timestamp) is not int or timestamp <= 0:
            raise ValueError('Invalid event timestamp')
        body = json.dumps({'object': 'whatsapp_business_account', 'entry': [
            {'changes': [{'field': 'messages', 'value': {
                'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': self.phone_number_id},
                'statuses': [{'id': mock_message_id, 'status': status,
                              'timestamp': str(timestamp)}]
            }}]}]}, separators=(',', ':'), sort_keys=True).encode('utf-8')
        sig = 'sha256=' + hmac.new(self._app_secret, body, hashlib.sha256).hexdigest()
        return body, sig

    def receive_status_fixture(self, raw_body: bytes, signature: str, *, now: datetime) -> dict:
        """Record signed sandbox status fixtures without a public HTTP endpoint.

        Reject inbound patient messages (they require a separate consentful
        workflow). Reject unknown provider IDs, wrong phone IDs and malformed
        partial callbacks as an atomic unit. Duplicate/late statuses do not
        regress the most recently recorded state.
        """
        _ensure_aware(now)
        self.verify_signature(raw_body, signature)
        try:
            document = json.loads(raw_body, object_pairs_hook=_reject_duplicate_json_fields)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('Invalid signed webhook JSON') from exc
        if not isinstance(document, dict) or document.get('object') != 'whatsapp_business_account':
            raise ValueError('Unexpected webhook object')
        entries = document.get('entry')
        if not isinstance(entries, list) or not 1 <= len(entries) <= 10:
            raise ValueError('Invalid webhook entries')
        statuses = []
        now_seconds = int(now.timestamp())
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get('changes'), list):
                raise ValueError('Invalid change collection')
            if not 1 <= len(entry['changes']) <= 10:
                raise ValueError('Invalid change count')
            for change in entry['changes']:
                if not isinstance(change, dict) or change.get('field') != 'messages':
                    raise ValueError('Unsupported change')
                value = change.get('value')
                if not isinstance(value, dict) or value.get('messaging_product') != 'whatsapp':
                    raise ValueError('Unexpected messaging product')
                meta = value.get('metadata')
                if (not isinstance(meta, dict) or
                        meta.get('phone_number_id') != self.phone_number_id):
                    raise PermissionError('Wrong clinic channel')
                # Don't silently consume patient replies with no workflow.
                if 'messages' in value or 'contacts' in value:
                    raise ValueError('Inbound patient messages are not supported')
                batch = value.get('statuses')
                if not isinstance(batch, list) or not 1 <= len(batch) <= _MAX_STATUSES:
                    raise ValueError('Invalid status batch')
                for item in batch:
                    if not isinstance(item, dict):
                        raise ValueError('Invalid status item')
                    msg, state, timestamp = item.get('id'), item.get('status'), item.get('timestamp')
                    if not isinstance(msg, str) or not _MOCK_ID.fullmatch(msg):
                        raise ValueError('Only known-format sandbox IDs accepted')
                    if state not in (*_ALLOWED, 'failed'):
                        raise ValueError('Unknown message state')
                    if not isinstance(timestamp, str) or not re.fullmatch('[0-9]{10}', timestamp):
                        raise ValueError('Invalid provider timestamp')
                    observed = int(timestamp)
                    # Do not trust ancient or future callbacks in this local
                    # fixture harness. Prod will need retention policy.
                    if observed < now_seconds - 72 * 3600 or observed > now_seconds + 300:
                        raise ValueError('Webhook timestamp outside window')
                    statuses.append((msg,state,observed))
                    if len(statuses) > _MAX_STATUSES:
                        raise ValueError('Webhook has too many statuses')
        agenda = DurableAgenda.open(self.db_path, self.clinic_id)
        with agenda.lock:
            db = agenda.lock.db
            self._bootstrap(db)
            # Validate *all* references before altering any status.
            existing = {}
            for msg, state, ts in statuses:
                if msg not in existing:
                    row = db.execute('''SELECT state,state_timestamp FROM whatsapp_mock_handoffs
                        WHERE clinic_id=? AND provider_message_id=? AND channel_id=?''',
                        (self.clinic_id, msg, self.phone_number_id)).fetchone()
                    if row is None:
                        raise LookupError('Unknown mock provider message ID')
                    existing[msg] = row
            recorded = 0
            duplicates = 0
            unchanged = 0
            for msg,state,ts in statuses:
                insertion = db.execute('''INSERT OR IGNORE INTO whatsapp_mock_receipts
                    (clinic_id,provider_message_id,delivery_status,event_timestamp)
                    VALUES (?,?,?,?)''',(self.clinic_id,msg,state,ts))
                if insertion.rowcount == 0:
                    duplicates += 1
                    continue
                recorded += 1
                old_state,old_time = existing[msg]
                # 'failed' only supersedes a not-yet-delivered message. Never
                # transform a delivered/read receipt into 'failed'. Likewise,
                # a retrying webhook cannot clear a previous failure.
                if old_state == 'failed' or (old_state in ('delivered','read') and state=='failed'):
                    unchanged += 1
                elif old_time is not None and (ts < old_time or
                        (ts == old_time and _ALLOWED.get(state, -1) <= _ALLOWED.get(old_state, -1))):
                    unchanged += 1
                elif state != 'failed' and _ALLOWED.get(state,0) < _ALLOWED.get(old_state,0):
                    unchanged += 1
                else:
                    db.execute('''UPDATE whatsapp_mock_handoffs SET state=?,state_timestamp=?
                        WHERE clinic_id=? AND provider_message_id=?''',
                        (state,ts,self.clinic_id,msg))
                    existing[msg] = (state,ts)
            return {'recorded':recorded,'duplicates':duplicates,'unchanged':unchanged,
                    'messages_sent':0,'demo_only':True}

    def stats(self) -> dict:
        agenda = DurableAgenda.open(self.db_path, self.clinic_id)
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            rows = agenda.lock.db.execute('''SELECT state,COUNT(*) FROM whatsapp_mock_handoffs
                WHERE clinic_id=? GROUP BY state''', (self.clinic_id,)).fetchall()
            return {'states':dict(rows),'messages_sent':0,'demo_only':True}
