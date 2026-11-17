"""Internal durable WRITE intent storage; no issuer, consent or callback route.

SCHEMA_SQL is review material, NEVER executed by this adapter. A separately
approved issuer must verify current write-enrollment permission BEFORE staging
an intent. This module only stores supplied records; a typed record or login/link
permission is not authorization. No state/PKCE/key generation or grant exists.
Provide exclusive fresh transactional connections, TLS, bounded timeouts, least
privilege, protected stable keys and redacted SQL/driver logs. No retries.
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
import json
from .google_write_storage_profile import storage_profile as _storage_profile

from .google_oauth_backend_http import OperatorContext
from .google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
from .google_oauth_readonly_preflight import _CLIENT, _validate_redirect
from .google_oauth_write_exchange import (
    ClaimedWriteOAuthIntent, WriteEnrollmentBinding, _validate_enrollment_binding,
    WRITE_PURPOSE, WRITE_SCOPES, _OPAQUE, _VERIFIER, _aware)

SCHEMA_SQL = """
CREATE SCHEMA nexus_google_write_oauth_v1;
CREATE TABLE nexus_google_write_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
"""
_PURPOSE = 'google-write-oauth-intent-v1'


class WriteIntentStorageRejected(PermissionError):
    pass


def _json(value):
    return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


def _context_data(context):
    if type(context) is not OperatorContext:
        raise ValueError()
    data=asdict(context)
    data['expires_at']=_aware(context.expires_at).isoformat()
    return data


def _validate(intent):
    if (type(intent) is not ClaimedWriteOAuthIntent or intent.purpose!=WRITE_PURPOSE
            or type(intent.context) is not OperatorContext or intent.scopes!=WRITE_SCOPES
            or type(intent.state) is not str or not _OPAQUE.fullmatch(intent.state)
            or type(intent.pkce_verifier) is not str or not _VERIFIER.fullmatch(intent.pkce_verifier)
            or type(intent.nonce) is not str or not _OPAQUE.fullmatch(intent.nonce)
            or type(intent.client_id) is not str or not _CLIENT.fullmatch(intent.client_id)
            or _aware(intent.expires_at)>_aware(intent.context.expires_at)):
        raise ValueError()
    _validate_redirect(intent.redirect_uri)
    if intent.enrollment_binding is not None:
        _validate_enrollment_binding(intent.enrollment_binding)


class PostgresWriteOAuthIntentStore:
    """Commit-acknowledged one-use claims, isolated from readonly state.

    store_intent is an INTERNAL persistence primitive, not enrollment approval.
    Public hosts must not expose it without a separately authenticated current
    write-enrollment permission check. No production issuer is wired here.
    Unknown commit outcomes must be privately reconciled, never retried by this
    adapter. A claim commits before decryption/expiry checks; bound malformed or
    expired records are burned. Wrong context cannot burn another session's row.
    """
    def __init__(self,connect,cipher,*,index_key,clock,storage_profile='legacy-v1'):
        self._storage = _storage_profile(storage_profile)
        if (not callable(connect) or type(cipher) is not EnvelopeCipher
                or type(index_key) is not bytes or len(index_key)!=32 or not callable(clock)):
            raise ValueError('Explicit WRITE intent dependencies required')
        self._connect,self._cipher,self._index,self._clock=connect,cipher,index_key,clock

    def __repr__(self):return 'PostgresWriteOAuthIntentStore(<private dependencies>)'

    def _state(self,state):
        if type(state) is not str or not _OPAQUE.fullmatch(state):raise ValueError()
        return _digest(self._index,self._storage.domain('write-oauth-state-v1'),[WRITE_PURPOSE,state])

    def _context(self,context):
        return _digest(self._index,self._storage.domain('write-oauth-context-v1'),[WRITE_PURPOSE,_context_data(context)])

    @contextmanager
    def _tx(self):
        conn=cur=None
        try:
            conn=self._connect()
            if getattr(conn,'autocommit',None) is not False:raise ValueError()
            cur=conn.cursor()
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',):raise ValueError()
            yield cur
            conn.commit()
        except Exception:
            if conn is not None:
                try:conn.rollback()
                except Exception:pass
            raise WriteIntentStorageRejected('WRITE intent unavailable; reconcile uncertain claims') from None
        finally:
            for obj in (cur,conn):
                if obj is not None:
                    try:obj.close()
                    except Exception:pass

    @staticmethod
    def _database_now(cur):
        cur.execute('SELECT clock_timestamp()')
        row=cur.fetchone()
        if row is None or len(row)!=1:raise ValueError()
        return _aware(row[0])

    def store_intent(self,intent):
        """Insert-only supplied intent. Does NOT issue approval or authorization."""
        try:
            _validate(intent)
            now=_aware(self._clock())
            if not now<intent.expires_at<=now+timedelta(minutes=10):raise ValueError()
            state,owner=self._state(intent.state),self._context(intent.context)
            data=asdict(intent);data['context']=_context_data(intent.context)
            data['expires_at']=intent.expires_at.isoformat()
            envelope=self._cipher.seal(self._storage.domain(_PURPOSE),state+owner,_json(data))
            with self._tx() as cur:
                before=self._database_now(cur)
                if before<now or before>=intent.expires_at:raise ValueError()
                cur.execute(f'INSERT INTO {self._storage.oauth_schema}.intents '
                    '(state_hash,context_hash,expires_at,key_id,nonce,ciphertext) '
                    'VALUES (%s,%s,%s,%s,%s,%s)',(state,owner,intent.expires_at,*envelope))
                fresh=self._database_now(cur)
                if not before<=fresh<intent.expires_at:raise ValueError()
            if not fresh<=_aware(self._clock())<intent.expires_at:raise ValueError()
        except Exception:
            raise WriteIntentStorageRejected('WRITE intent unavailable; reconcile uncertain claims') from None

    def claim_write_intent(self,*,state,context,now,purpose):
        """Exact exchange-core claim contract. No token request until return."""
        try:
            if purpose!=WRITE_PURPOSE:raise ValueError()
            started=_aware(self._clock());_aware(now)
            if not now<=started<context.expires_at:raise ValueError()
            locator,owner=self._state(state),self._context(context)
            with self._tx() as cur:
                cur.execute(f'DELETE FROM {self._storage.oauth_schema}.intents '
                    'WHERE state_hash=%s AND context_hash=%s '
                    'RETURNING expires_at,key_id,nonce,ciphertext',(locator,owner))
                row=cur.fetchone()
                observed=self._database_now(cur)
            # Commit ACK happened; only now inspect/decrypt the consumed row.
            if row is None or len(row)!=4 or observed<started:raise ValueError()
            plaintext=self._cipher.open(self._storage.domain(_PURPOSE),locator+owner,row[1:])
            if type(plaintext) is not bytes or len(plaintext)>32768:raise ValueError()
            data=json.loads(plaintext,object_pairs_hook=_unique_object)
            if type(data) is not dict or set(data)!=set(ClaimedWriteOAuthIntent.__dataclass_fields__):raise ValueError()
            context_data=data['context']
            if type(context_data) is not dict or set(context_data)!=set(OperatorContext.__dataclass_fields__):raise ValueError()
            context_data['expires_at']=datetime.fromisoformat(context_data['expires_at'])
            data['context']=OperatorContext(**context_data)
            data['expires_at']=datetime.fromisoformat(data['expires_at'])
            if type(data['scopes']) is not list:raise ValueError()
            data['scopes']=tuple(data['scopes'])
            enrollment=data['enrollment_binding']
            if enrollment is not None:
                if type(enrollment) is not dict or set(enrollment)!=set(WriteEnrollmentBinding.__dataclass_fields__):raise ValueError()
                data['enrollment_binding']=WriteEnrollmentBinding(**enrollment)
            intent=ClaimedWriteOAuthIntent(**data);_validate(intent)
            final=_aware(self._clock())
            if (intent.context!=context or intent.state!=state or intent.expires_at!=row[0]
                    or not observed<=final<min(intent.expires_at,context.expires_at)):
                raise ValueError()
            return intent
        except Exception:
            raise WriteIntentStorageRejected('WRITE intent unavailable; reconcile uncertain claims') from None
