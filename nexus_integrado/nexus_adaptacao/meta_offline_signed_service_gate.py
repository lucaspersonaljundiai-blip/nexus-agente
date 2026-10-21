"""Signed OFFLINE WhatsApp worker identity assertion gate.

Simulates service-to-service authentication before issuing scoped preview
permits; does not provide real IAM, mTLS, KMS, a public API, or outbound Meta
permissions. A test-only direct issuer remains in OfflineMetaWorkerPermitAuthority:
DO NOT expose either object to untrusted callers or reuse in production.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields
from .meta_offline_worker_authorization import OfflineMetaWorkerPermitAuthority
from .rules import _ensure_aware

_IDENT = re.compile(r'[a-z][a-z0-9_-]{2,47}\Z')
_NONCE = re.compile(r'[0-9a-f]{32}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_SIGNATURE = re.compile(r'sha256=[a-f0-9]{64}\Z')
_FIELDS = frozenset({
    'clinic_id', 'worker_id', 'action', 'event_ref',
    'nonce', 'issued_at', 'expires_at'
})


class OfflineSignedMetaServiceGate:
    """Local HMAC-authenticated, replay-fenced permit provisioning boundary.

    Keys are independent long random service keys supplied out of band, not
    stored in SQLite. Issuance consumes a signed nonce before creating a
    permit; if permit issuance fails, the assertion stays spent.
    """

    def __init__(self, authority: OfflineMetaWorkerPermitAuthority, *,
                 service_keys: dict[str, dict[str, bytes]]):
        if type(authority) is not OfflineMetaWorkerPermitAuthority:
            raise TypeError('Offline permit authority required')
        if (type(service_keys) is not dict or not service_keys or
            set(service_keys)!=set(authority._allowed)):
            raise ValueError('Exactly configured clinic identities required')
        seen=set()
        for clinic, worker_keys in service_keys.items():
            if (type(worker_keys) is not dict or
                set(worker_keys)!=authority._allowed[clinic]):
                raise ValueError('Untrusted worker identity map')
            for worker_id,key in worker_keys.items():
                if (type(worker_id) is not str or not _IDENT.fullmatch(worker_id)
                    or type(key) is not bytes or len(key)!=32 or
                    key==authority._key or key in authority._inbox._keys.values()
                    or key==authority._inbox._index_key or key in seen):
                    raise ValueError('Identity secret invalid or reused')
                seen.add(key)
        self._authority=authority
        self._service_keys={clinic:dict(workers)
                            for clinic,workers in service_keys.items()}
        with authority._inbox._connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS meta_offline_service_assertions (
                clinic_id TEXT NOT NULL,
                nonce_digest TEXT NOT NULL,
                worker_digest TEXT NOT NULL,
                consumed_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,nonce_digest))''')

    @staticmethod
    def _time(value: str) -> datetime:
        if type(value) is not str or len(value)>35:
            raise ValueError('Invalid identity time')
        try:
            moment=datetime.fromisoformat(value)
            _ensure_aware(moment)
            return moment.astimezone(timezone.utc)
        except (TypeError,ValueError):
            raise ValueError('Invalid identity time') from None

    def authorize_and_issue(self, raw: bytes, signature: str, *,
                            now: datetime):
        """Return one offline permit only from a fresh signed service claim."""
        _ensure_aware(now)
        if type(raw) is not bytes or not 1<=len(raw)<=4096:
            raise ValueError('Signed claim size invalid')
        if type(signature) is not str or not _SIGNATURE.fullmatch(signature):
            raise PermissionError('Missing service signature')

        def reject_constant(_):
            raise ValueError('Nonfinite identity claim')
        try:
            data=json.loads(raw,
                object_pairs_hook=_reject_duplicate_json_fields,
                parse_constant=reject_constant)
        except (UnicodeDecodeError,TypeError,ValueError,json.JSONDecodeError):
            raise ValueError('Invalid identity claim') from None
        if type(data) is not dict or set(data)!=_FIELDS:
            raise ValueError('Unexpected identity claim')
        clinic=data['clinic_id']
        worker=data['worker_id']
        if (type(clinic) is not str or clinic not in self._service_keys or
            type(worker) is not str or worker not in self._service_keys[clinic]):
            raise PermissionError('Untrusted service identity')
        expected='sha256='+hmac.new(
            self._service_keys[clinic][worker],raw,sha256).hexdigest()
        if not hmac.compare_digest(expected,signature):
            raise PermissionError('Service signature invalid')
        nonce=data['nonce']
        action=data['action']
        ref=data['event_ref']
        if type(nonce) is not str or not _NONCE.fullmatch(nonce):
            raise ValueError('Invalid claim nonce')
        if (type(action) is not str or action not in
                ('claim_preview','inspect_preview')):
            raise ValueError('Unsupported service permission')
        if (action=='claim_preview' and ref is not None or
                action=='inspect_preview' and (
                    type(ref) is not str or not _DIGEST.fullmatch(ref))):
            raise ValueError('Missing exact event scope')
        issued=self._time(data['issued_at'])
        expires=self._time(data['expires_at'])
        instant=now.astimezone(timezone.utc)
        if (issued>instant+timedelta(seconds=15) or
                instant-issued>timedelta(seconds=90) or
                expires<=instant+timedelta(seconds=10) or
                expires<=issued or
                expires-issued>timedelta(seconds=120)):
            raise PermissionError('Service identity claim expired or implausible')
        deadline=int((expires-instant).total_seconds())
        ttl=min(90,deadline)
        if ttl<10:
            raise PermissionError('Service assertion remaining TTL too short')
        index=self._authority._digest(clinic,'assertion',nonce)
        worker_index=self._authority._digest(clinic,'worker',worker)
        with self._authority._inbox._write() as db:
            prior=db.execute('''SELECT 1 FROM meta_offline_service_assertions
                WHERE clinic_id=? AND nonce_digest=?''',(clinic,index)).fetchone()
            if prior is not None:
                raise PermissionError('Service assertion already consumed')
            db.execute('''INSERT INTO meta_offline_service_assertions VALUES
                (?,?,?,?)''',(clinic,index,worker_index,instant.isoformat()))
        # Fail-closed order: burn signed assertion before issuing permit.
        return self._authority.issue_test_permit(
            clinic_id=clinic,worker_id=worker,action=action,
            event_ref=ref,now=now,ttl_seconds=ttl)

    def counts(self, *, clinic_id: str) -> dict:
        if type(clinic_id) is not str or clinic_id not in self._service_keys:
            raise PermissionError('Unconfigured service clinic')
        with self._authority._inbox._connection() as db:
            count=db.execute('''SELECT COUNT(*) FROM meta_offline_service_assertions
                WHERE clinic_id=?''',(clinic_id,)).fetchone()[0]
        return {
            'clinic_id':clinic_id,
            'consumed_signed_assertions':count,
            'external_identity_provider_verified':False,
            'automatic_whatsapp_sending_enabled':False,
            'preproduction_only':True,
        }
