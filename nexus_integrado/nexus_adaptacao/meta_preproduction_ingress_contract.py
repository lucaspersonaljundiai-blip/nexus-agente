"""Offline Meta webhook ingress adapter with durable encrypted storage.

This component does not start an HTTP listener or ACK real provider traffic.
GET rehearses Meta subscription handshake. POST checks HMAC, tenant routing,
and encrypted durable persistence, but deliberately returns HTTP 503 even when
saved because there is no authorized, production-grade inbox consumer or KMS.

Never expose this test adapter as an internet route or use real patient data.
"""
from __future__ import annotations

from datetime import datetime
import sqlite3

from .meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from .meta_webhook_handshake import verify_meta_subscription_query

_META_ROUTE='/integrations/meta/webhook'
_MAX_BODY=64*1024


class MetaPreproductionIngressContract:
    """Fail-closed GET/POST wire contract for fictional Meta callbacks."""

    def __init__(self, inbox: WhatsAppEncryptedIngress, *, verify_token: str):
        if type(inbox) is not WhatsAppEncryptedIngress:
            raise TypeError('Preproduction encrypted inbox required')
        if (type(verify_token) is not str or
                not 32<=len(verify_token)<=512 or
                any(not 33<=ord(ch)<=126 for ch in verify_token)):
            raise ValueError('Webhook verification token must be private')
        self._inbox=inbox
        self._verify_token=verify_token

    def inspect(self, *, method: str, path: str, https_attested: bool,
                raw_query: str='', body: bytes=b'', signature: str='',
                content_type: str='application/json',
                now: datetime | None=None) -> dict:
        """Decision contract, not a live request handler.

        https_attested may ONLY be set by a trusted reverse proxy/adapter
        after transport verification; never take it from a client header.
        """
        if https_attested is not True or path!=_META_ROUTE:
            raise PermissionError('Invalid trusted HTTPS callback route')
        if method=='GET':
            if body or signature or content_type!='application/json':
                raise ValueError('Unexpected GET callback fields')
            reply=verify_meta_subscription_query(
                raw_query=raw_query,configured_verify_token=self._verify_token)
            return {
                'http_status':200,
                'content_type':'text/plain; charset=utf-8',
                'body':reply['body'],
                'simulated_subscription_only':True,
                'provider_post_ack_authorized':False,
                'encrypted_events_added':0,
                'messages_sent':0,
            }
        if method!='POST':
            raise ValueError('Unsupported Meta method')
        if raw_query or content_type!='application/json':
            raise ValueError('Unexpected signed POST framing')
        if type(body) is not bytes or not 0<len(body)<=_MAX_BODY:
            raise ValueError('Webhook body size rejected')
        if type(signature) is not str or not signature:
            raise PermissionError('Missing signed provider header')
        if type(now) is not datetime or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError('Aware clock required')
        # Anything not durably encrypted must not be represented as received.
        # Even on success, 503 blocks real provider ACK: a processor, KMS,
        # rate limits and delivery contracts remain external requirements.
        try:
            report=self._inbox.persist_signed(body,signature,now=now)
        except PermissionError:
            return self._blocked('unauthorized_webhook',403)
        except (ValueError,TypeError,KeyError,sqlite3.Error,OSError):
            return self._blocked('inbound_unavailable',503)
        return {
            **self._blocked('preproduction_ingress_only',503),
            'signature_verified':True,
            'encrypted_events_added':report['new_events'],
            'duplicate_events':report['duplicates'],
            'encrypted_durable_local':True,
        }

    @staticmethod
    def _blocked(reason,code):
        return {
            'http_status':code,
            'content_type':'text/plain; charset=utf-8',
            'body':reason,
            'provider_post_ack_authorized':False,
            'retry_guaranteed':False,
            'encrypted_events_added':0,
            'messages_sent':0,
            'appointments_created':0,
            'live_whatsapp_connected':False,
            'preproduction_only':True,
        }
