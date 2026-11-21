"""Minimal receiver lookup for signed callbacks of native V8 messages.

Only two SELECT grants are needed. Raw callbacks are still appended to the
original V8 inbox; this reader cannot claim, send, or change any appointment.
"""
from contextlib import closing
import hashlib
import hmac
import json
import re

from .v8_session_protocol import sender_digest


class NativeReceiptRouter:
    def __init__(self, connect, *, binding, digest_key, enabled=False, authority=lambda: False):
        self.connect, self.binding, self.key = connect, dict(binding), digest_key
        self.enabled, self.authority = enabled, authority

    def _digest(self, domain, value):
        b = self.binding
        raw = json.dumps([domain,b['clinic_id'],b['phone_id'],value], ensure_ascii=False,
                         sort_keys=True, separators=(',', ':')).encode()
        return hmac.new(self.key, raw, hashlib.sha256).hexdigest()

    def receipt_route(self, event):
        if self.enabled is not True or self.authority() is not True:
            return None
        b = self.binding
        if (type(event) is not dict or event.get('kind') != 'STATUS'
                or type(event.get('provider_event_id')) is not str
                or re.fullmatch(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}', event['provider_event_id']) is None
                or event.get('sender_digest') != sender_digest(digest_key=self.key,
                    clinic_id=b['clinic_id'], sender=b['sender'])):
            raise PermissionError('Authenticated native receipt required')
        with closing(self.connect()) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                    cur.execute('SELECT session_id FROM nexus_v7_test.v8_change_receipt_routes '
                        'WHERE provider_id=%s AND clinic_id=%s AND phone_id=%s AND recipient=%s',
                        (event['provider_event_id'], b['clinic_id'], b['phone_id'], b['sender']))
                    changes = cur.fetchall()
                    cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_briefings '
                        'WHERE clinic_id=%s AND phone_id=%s AND recipient_digest=%s AND provider_digest=%s '
                        "AND state IN ('ACCEPTED','DELIVERED','FAILED')",
                        (b['clinic_id'], b['phone_id'], self._digest('nexus-v8-briefing-recipient-v1', b['sender']),
                         self._digest('nexus-v8-briefing-provider-v1',
                            [self._digest('nexus-v8-briefing-recipient-v1', b['sender']), event['provider_event_id']])))
                    briefings = cur.fetchall()
                if len(changes)+len(briefings) > 1:
                    raise PermissionError('Ambiguous native receipt owner')
                if self.authority() is not True:
                    raise PermissionError('Native receipt reader revoked')
                rows = changes+briefings
                return {'kind': 'SESSION', 'id': rows[0][0]} if rows else None
            finally:
                conn.rollback()
