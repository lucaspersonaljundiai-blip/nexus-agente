"""Internal isolated WRITE credential vault; no grants, policy or activation.

Only an independently trusted exchange-core->vault path may call store_verified.
VerifiedPendingWriteTokens construction is NOT verification. enrollment_reference
is metadata, NOT proof of consumed durable claim (intent claims leave no tombstone).
Current write policy/explicit human and clinic consent remain mandatory at use;
this module never creates CurrentCreateAuthorization or changes readonly tokens.
SCHEMA_SQL is a review specification only, never executed. No retry/refresh/API.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
from .google_write_storage_profile import storage_profile as _storage_profile

from .google_oauth_backend_http import OperatorContext
from .google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
from .google_oauth_write_exchange import VerifiedPendingWriteTokens, WRITE_SCOPES, _TOKEN, _aware
from .google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore

SCHEMA_SQL = """
CREATE TABLE nexus_google_write_oauth_v1.credential_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32)
);
CREATE TABLE nexus_google_write_oauth_v1.credentials (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 credential_ref BYTEA UNIQUE NOT NULL CHECK (octet_length(credential_ref)=32),
 enrollment_hash BYTEA UNIQUE NOT NULL CHECK (octet_length(enrollment_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
"""
_PURPOSE='google-write-credential-v1'


class WriteVaultRejected(PermissionError):pass


@dataclass(frozen=True,repr=False)
class WriteStorageReceipt:
    credential_ref: str = field(repr=False)
    storage_acknowledged: bool
    reconciliation_required: bool
    def __repr__(self):
        return ('WriteStorageReceipt(<redacted>, storage_acknowledged='+
                str(self.storage_acknowledged)+', reconciliation_required='+
                str(self.reconciliation_required)+', write_authorized=False)')


@dataclass(frozen=True,repr=False)
class StoredWriteCredentialSnapshot:
    """Access-only snapshot, never a grant, current policy or consent evidence."""
    operator_id: str
    clinic_id: str
    calendar_id: str
    google_account: str = field(repr=False)
    credential_ref: str = field(repr=False)
    access_token: str = field(repr=False,compare=False)
    expires_at: datetime
    granted_scopes: tuple[str,...]
    def __repr__(self):return 'StoredWriteCredentialSnapshot(<redacted>, write_authorized=False)'


def _text(value):
    if (type(value) is not str or not 1<=len(value)<=512
            or any(ord(c)<33 or ord(c)==127 for c in value)):raise ValueError()
    return value


class PostgresWriteCredentialVault:
    """Fresh bounded exclusive DBAPI connections required, with redacted logs.

    Three ACK boundaries: acquire persistent lock; insert encrypted credential;
    release exact owned lock only after known INSERT ACK. Uncertain INSERT keeps
    the lock. Unlock failure returns acknowledged storage + reconciliation, never
    false unknown storage or an authorization claim. No lock TTL/unlock endpoint.
    Reads reject extant locks. Snapshots can become stale immediately; current
    policy/session/revocation MUST be revalidated by the eventual writer.
    """
    def __init__(self,connect,cipher,*,index_key,clock,storage_profile='legacy-v1'):
        self._storage = _storage_profile(storage_profile)
        # Reuse only the reviewed generic transactional/clock mechanics, NOT the
        # intent table or any readonly namespace. Constructors perform no I/O.
        self._db=PostgresWriteOAuthIntentStore(connect,cipher,index_key=index_key,clock=clock,storage_profile=storage_profile)
        self._cipher,self._index,self._clock=cipher,index_key,clock

    def __repr__(self):return 'PostgresWriteCredentialVault(<private dependencies>)'

    def _binding(self,context):
        if type(context) is not OperatorContext:raise ValueError()
        return self._binding_fields(self._context_fields(context))

    @staticmethod
    def _context_fields(context):
        if type(context) is not OperatorContext:raise ValueError()
        return dict(operator_id=context.operator_id,clinic_id=context.clinic_id,
                    calendar_id=context.calendar_id,google_account=context.expected_google_account)

    def _binding_fields(self,fields):
        keys=('operator_id','clinic_id','calendar_id','google_account')
        if type(fields) is not dict or set(fields)!=set(keys):raise ValueError()
        return _digest(self._index,self._storage.domain('write-credential-binding-v1'),[_text(fields[k]) for k in keys])

    def preview_credential_reference(self,context,*,enrollment_reference):
        """Pure deterministic identifier preview, NOT storage or authority.

        A separately approved enrollment policy may prebind this reference while
        CREATE remains disabled. No session/policy permission is inferred here.
        """
        try:
            binding=self._binding(context);_text(enrollment_reference)
            enrollment=_digest(self._index,self._storage.domain('write-enrollment-metadata-v1'),[enrollment_reference])
            return _digest(self._index,self._storage.domain('write-credential-reference-v1'),[binding.hex(),enrollment.hex()]).hex()
        except Exception:
            raise WriteVaultRejected('WRITE credential reference unavailable') from None

    def _fresh(self,context,previous):
        now=_aware(self._clock())
        if now<previous or now>=_aware(context.expires_at):raise ValueError()
        return now

    def store_verified(self,tokens,*,context,enrollment_reference):
        """Insert-only internal persistence, NOT an enrollment permission check."""
        try:
            started=_aware(self._clock());binding=self._binding(context)
            self._fresh(context,started);_text(enrollment_reference)
            if (type(tokens) is not VerifiedPendingWriteTokens
                    or (tokens.operator_id,tokens.clinic_id,tokens.calendar_id,tokens.google_account)!=
                       (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)
                    or tokens.granted_scopes!=WRITE_SCOPES
                    or any(type(v) is not str or not _TOKEN.fullmatch(v)
                           for v in (tokens.access_token,tokens.refresh_token))
                    or started+timedelta(minutes=5)>=_aware(tokens.expires_at)):
                raise ValueError()
            enrollment=_digest(self._index,self._storage.domain('write-enrollment-metadata-v1'),[enrollment_reference])
            reference=bytes.fromhex(self.preview_credential_reference(context,
                enrollment_reference=enrollment_reference))
            data=dict(operator_id=tokens.operator_id,clinic_id=tokens.clinic_id,
                calendar_id=tokens.calendar_id,google_account=tokens.google_account,
                access_token=tokens.access_token,refresh_token=tokens.refresh_token,
                expires_at=tokens.expires_at.isoformat(),granted_scopes=tokens.granted_scopes,
                enrollment_reference=enrollment_reference)
            if tokens.oauth_client_id is not None:
                data['oauth_client_id']=_text(tokens.oauth_client_id)
            envelope=self._cipher.seal(self._storage.domain(_PURPOSE),binding+reference,
                json.dumps(data,sort_keys=True,separators=(',',':')).encode())
            with self._db._tx() as cur:
                cur.execute(f'INSERT INTO {self._storage.oauth_schema}.credential_locks '
                    '(binding_hash,owner_hash) SELECT %s,%s WHERE NOT EXISTS '
                    f'(SELECT 1 FROM {self._storage.oauth_schema}.credentials WHERE binding_hash=%s) '
                    'ON CONFLICT DO NOTHING RETURNING binding_hash',(binding,reference,binding))
                if cur.fetchone() is None:raise ValueError()
            checked=self._fresh(context,started)
            with self._db._tx() as cur:
                observed=self._db._database_now(cur)
                if not checked<=observed<min(context.expires_at,tokens.expires_at-timedelta(minutes=2)):
                    raise ValueError()
                cur.execute(f'INSERT INTO {self._storage.oauth_schema}.credentials '
                    '(binding_hash,credential_ref,enrollment_hash,key_id,nonce,ciphertext) '
                    f'SELECT %s,%s,%s,%s,%s,%s FROM {self._storage.oauth_schema}.credential_locks '
                    'WHERE binding_hash=%s AND owner_hash=%s RETURNING credential_ref',
                    (binding,reference,enrollment,*envelope,binding,reference))
                if cur.fetchone()!=(reference,):raise ValueError()
            # Storage is now known ACKed. Subsequent failures must not pretend
            # its outcome is unknown or retry INSERT/exchange.
        except Exception:
            raise WriteVaultRejected('WRITE credential unavailable; reconcile before retry') from None
        try:
            self._fresh(context,observed)
            with self._db._tx() as cur:
                cur.execute(f'DELETE FROM {self._storage.oauth_schema}.credential_locks '
                    'WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(binding,reference))
                if cur.fetchone()!=(binding,):raise ValueError()
            self._fresh(context,observed)
            return WriteStorageReceipt(reference.hex(),True,False)
        except Exception:
            return WriteStorageReceipt(reference.hex(),True,True)

    def load_access_snapshot(self,context):
        """No refresh token returned; this snapshot alone permits no write."""
        try:
            fields=self._context_fields(context)
            return self._load_access_binding(fields,context.expires_at)
        except Exception:
            raise WriteVaultRejected('WRITE credential unavailable; reconcile before retry') from None

    def _load_access_binding(self,fields,deadline,*,expected_principal=None):
        """Internal read-only binding lookup, not a replacement human context."""
        try:
            started=_aware(self._clock());binding=self._binding_fields(fields);deadline=_aware(deadline)
            before=_aware(self._clock())
            if not started<=before<deadline:raise ValueError()
            with self._db._tx() as cur:
                if expected_principal is not None and self._storage.name != 'legacy-v1':
                    raise ValueError('V6 service custody requires separate verifier')
                if expected_principal is not None:
                    from .google_service_delegation_pg import _principal
                    from .google_service_read_credential import _check_source_read_custody
                    if _principal(cur)!=expected_principal:raise ValueError()
                    _check_source_read_custody(cur,expected_principal,'write_vault')
                cur.execute('SELECT c.credential_ref,c.enrollment_hash,c.key_id,c.nonce,c.ciphertext '
                    f'FROM {self._storage.oauth_schema}.credentials c WHERE c.binding_hash=%s '
                    f'AND NOT EXISTS (SELECT 1 FROM {self._storage.oauth_schema}.credential_locks l '
                    'WHERE l.binding_hash=c.binding_hash)',(binding,))
                row=cur.fetchone()
                if expected_principal is not None:
                    _check_source_read_custody(cur,expected_principal,'write_vault')
                    if _principal(cur)!=expected_principal:raise ValueError()
            data,reference,expiry=self._decode_fields(fields,row)
            final=_aware(self._clock())
            if not before<=final<deadline or final+timedelta(minutes=2)>=expiry:raise ValueError()
            return StoredWriteCredentialSnapshot(fields['operator_id'],fields['clinic_id'],
                fields['calendar_id'],fields['google_account'],reference.hex(),
                data['access_token'],expiry,WRITE_SCOPES)
        except Exception:
            raise WriteVaultRejected('WRITE credential unavailable; reconcile before retry') from None

    def _decode_row(self,context,row):
        """Internal secret payload; never return from a host/application API."""
        return self._decode_fields(self._context_fields(context),row)

    def _decode_fields(self,fields,row):
        """Pure strict existing WRITE payload decoder; output contains secrets."""
        binding=self._binding_fields(fields)
        if row is None or len(row)!=5:raise ValueError()
        if any(type(value) not in (bytes,bytearray,memoryview) or len(value)!=32
               for value in row[:2]):raise ValueError()
        reference,enrollment=bytes(row[0]),bytes(row[1])
        if len(reference)!=32 or len(enrollment)!=32:raise ValueError()
        raw=self._cipher.open(self._storage.domain(_PURPOSE),binding+reference,row[2:])
        if type(raw) is not bytes or len(raw)>32768:raise ValueError()
        data=json.loads(raw,object_pairs_hook=_unique_object)
        if type(data) is not dict or set(data)-{'oauth_client_id'}!={'operator_id','clinic_id','calendar_id',
                'google_account','access_token','refresh_token','expires_at','granted_scopes',
                'enrollment_reference'}:raise ValueError()
        if (tuple(data[key] for key in ('operator_id','clinic_id','calendar_id','google_account'))!=
                tuple(fields[key] for key in ('operator_id','clinic_id','calendar_id','google_account'))
                or type(data['granted_scopes']) is not list or tuple(data['granted_scopes'])!=WRITE_SCOPES
                or any(type(data[key]) is not str or not _TOKEN.fullmatch(data[key])
                       for key in ('access_token','refresh_token'))):raise ValueError()
        if 'oauth_client_id' in data:_text(data['oauth_client_id'])
        actual=_digest(self._index,self._storage.domain('write-enrollment-metadata-v1'),[_text(data['enrollment_reference'])])
        if actual!=enrollment or reference!=_digest(self._index,self._storage.domain('write-credential-reference-v1'),
                [binding.hex(),actual.hex()]):raise ValueError()
        expiry=_aware(datetime.fromisoformat(data['expires_at']))
        return data,reference,expiry
