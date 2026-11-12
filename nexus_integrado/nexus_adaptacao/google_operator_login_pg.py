"""PostgreSQL operator login persistence, not a configured/deployed database.

SCHEMA_SQL is review material only: no migration, credentials, bootstrap grants,
connection, key generation or network activity on import/constructor. Host must
supply exclusive autocommit=False connections, TLS, bounded lock/statement/connect
timeouts, synchronized UTC clocks, least privilege and redacted DB/proxy logs.
Use a separately approved key manager and independent stable HMAC index key.

Login completion is one transaction: approved principal/bootstrap, session
rotation, insert-only session and intent completion. Browser callback cache has a
different hash namespace from core preauth: it is NOT deleted by that transaction.
It remains encrypted until TTL cleanup; the unique consumed/completed intent is
the authoritative barrier against reuse. Cleanup and bootstrap provisioning are
separate privileged operations, deliberately not exposed by this adapter.
"""
from contextlib import contextmanager
from dataclasses import asdict,replace
from datetime import datetime
import hashlib
import hmac
import json
import logging

from .google_oauth_backend_http import OperatorContext
from .google_oauth_pg_storage import EnvelopeCipher
from .google_oauth_operator_session import AuthenticatedOperatorSession
from .google_operator_login import LoginIntent,SupervisedFirstAdmin
from .google_operator_login_http import BrowserCallbackState,ConsumedStartChallenge

SCHEMA_SQL='''
CREATE SCHEMA nexus_operator_v1;
CREATE TABLE nexus_operator_v1.login_intents (
 state_hash BYTEA PRIMARY KEY CHECK(octet_length(state_hash)=32),
 browser_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(browser_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL,
 claimed_at TIMESTAMPTZ, completed_at TIMESTAMPTZ
);
CREATE TABLE nexus_operator_v1.bootstrap (
 approval_hash BYTEA PRIMARY KEY CHECK(octet_length(approval_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, consumed_at TIMESTAMPTZ,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.principals (
 subject_hash BYTEA PRIMARY KEY CHECK(octet_length(subject_hash)=32),
 clinic_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(clinic_hash)=32),
 active BOOLEAN NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.sessions (
 session_hash BYTEA PRIMARY KEY CHECK(octet_length(session_hash)=32),
 subject_hash BYTEA NOT NULL REFERENCES nexus_operator_v1.principals(subject_hash),
 expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_starts (
 cookie_hash BYTEA PRIMARY KEY CHECK(octet_length(cookie_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32), expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_callbacks (
 browser_hash BYTEA PRIMARY KEY CHECK(octet_length(browser_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE INDEX operator_sessions_expiry ON nexus_operator_v1.sessions(expires_at);
CREATE INDEX operator_intents_expiry ON nexus_operator_v1.login_intents(expires_at);
CREATE INDEX operator_callbacks_expiry ON nexus_operator_v1.browser_callbacks(expires_at);
CREATE INDEX operator_starts_expiry ON nexus_operator_v1.browser_starts(expires_at);
'''


class OperatorStorageRejected(RuntimeError):pass


def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


def _hash(value):
    if type(value) is not bytes or len(value)!=32:raise ValueError()
    return value


def _text(value):
    if type(value) is not str or not 1<=len(value)<=512:raise ValueError()
    return value


def _json(value):
    def encode(v):
        if _aware(v):return v.isoformat()
        if type(v) is bytes:return v.hex()
        raise ValueError()
    return json.dumps(value,sort_keys=True,separators=(',',':'),default=encode,allow_nan=False).encode()


def _parse(raw):
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError()
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))


def _date(value):
    parsed=datetime.fromisoformat(value)
    if not _aware(parsed):raise ValueError()
    return parsed


def _approval(data):
    if type(data) is not dict or set(data)!={'approval_id','expected_subject','operator_id','clinic_id','calendar_id','expires_at'}:raise ValueError()
    return SupervisedFirstAdmin(**(data|{'expires_at':_date(data['expires_at'])}))


def _intent(data):
    if type(data) is not dict or set(data)!=set(LoginIntent.__dataclass_fields__):raise ValueError()
    d=dict(data)
    for k in ('state_digest','preauth_digest','csrf_digest'):
        d[k]=_hash(bytes.fromhex(d[k]))
    if d['previous_session_digest'] is not None:d['previous_session_digest']=_hash(bytes.fromhex(d['previous_session_digest']))
    for k in ('created_at','expires_at'):d[k]=_date(d[k])
    if d['bootstrap'] is not None:d['bootstrap']=_approval(d['bootstrap'])
    return LoginIntent(**d)


def _session(data):
    if type(data) is not dict or set(data)!={'context','authenticated_at','revoked','google_link_authorized'}:raise ValueError()
    context=data['context']
    if type(context) is not dict or set(context)!=set(OperatorContext.__dataclass_fields__):raise ValueError()
    if type(data['revoked']) is not bool or type(data['google_link_authorized']) is not bool:raise ValueError()
    return AuthenticatedOperatorSession(OperatorContext(**(context|{'expires_at':_date(context['expires_at'])})),
        _date(data['authenticated_at']),data['revoked'],data['google_link_authorized'])


class PostgresOperatorLoginStore:
    """Implements login repository, browser store and digest session lookup.

    Caller must not retry an ambiguous write/commit automatically. Session lookup
    joins active principals so deactivation is effective without stale caches.
    All ciphertext is purpose/locator-bound through existing AES-GCM envelope.
    This module has SQL/crypto offline tests, not PostgreSQL execution evidence.
    """
    def __init__(self,connect,cipher,*,index_key):
        if not callable(connect) or type(cipher) is not EnvelopeCipher or type(index_key) is not bytes or len(index_key)!=32:
            raise ValueError('Invalid operator storage configuration')
        self._connect,self._cipher,self._index_key=connect,cipher,index_key

    def __repr__(self):return 'PostgresOperatorLoginStore(<injected dependencies>)'

    def _index(self,purpose,values):
        return hmac.digest(self._index_key,_json(['nexus-operator-index-v1',purpose,values]),'sha256')

    def _seal(self,purpose,locator,data):return self._cipher.seal(purpose,locator,_json(data))
    def _open(self,purpose,locator,row):return _parse(self._cipher.open(purpose,locator,row))

    @contextmanager
    def _tx(self):
        con=cur=None
        try:
            con=self._connect()
            if getattr(con,'autocommit',None) is not False:raise ValueError()
            cur=con.cursor()
            yield cur
            con.commit()
        except Exception:
            if con is not None:
                try:con.rollback()
                except Exception:pass
            raise OperatorStorageRejected('Operator storage unavailable; reconcile uncertain writes') from None
        finally:
            if cur is not None:
                try:cur.close()
                except Exception:pass
            if con is not None:
                try:con.close()
                except Exception:pass

    @staticmethod
    def _now(cur,minimum=None,deadline=None):
        cur.execute('SELECT clock_timestamp()')
        row=cur.fetchone();now=row[0] if row else None
        if (not _aware(now) or (minimum is not None and (not _aware(minimum) or now<minimum))
                or (deadline is not None and (not _aware(deadline) or now>=deadline))):raise ValueError()
        return now

    def put_intent(self,intent,now):
        with self._tx() as cur:
            if type(intent) is not LoginIntent or intent.profile!='nexus-google-operator-login-v1':raise ValueError()
            _hash(intent.state_digest);_hash(intent.preauth_digest);_hash(intent.csrf_digest)
            self._now(cur,now,intent.expires_at)
            envelope=self._seal('operator-login-intent',intent.state_digest,asdict(intent))
            cur.execute('INSERT INTO nexus_operator_v1.login_intents '
                '(state_hash,browser_hash,csrf_hash,expires_at,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                (intent.state_digest,intent.preauth_digest,intent.csrf_digest,intent.expires_at,*envelope))
            self._now(cur,now,intent.expires_at)

    def take_intent(self,state_digest,preauth_digest,csrf_digest,now):
        # Claim is committed before expiry/decryption checks: malformed/expired
        # rightful state burns. A foreign browser/CSRF never matches the UPDATE.
        with self._tx() as cur:
            for d in (state_digest,preauth_digest,csrf_digest):_hash(d)
            self._now(cur,now)
            cur.execute('UPDATE nexus_operator_v1.login_intents SET claimed_at=clock_timestamp() '
                'WHERE state_hash=%s AND browser_hash=%s AND csrf_hash=%s '
                'AND claimed_at IS NULL AND completed_at IS NULL '
                'RETURNING expires_at,key_id,nonce,ciphertext',
                (state_digest,preauth_digest,csrf_digest))
            row=cur.fetchone()
            if row is None:raise ValueError()
            current=self._now(cur,now)
        try:
            if not current<row[0]:raise ValueError()
            intent=_intent(self._open('operator-login-intent',state_digest,row[1:]))
            if (intent.state_digest!=state_digest or intent.preauth_digest!=preauth_digest
                    or intent.csrf_digest!=csrf_digest or intent.expires_at!=row[0]
                    or not intent.created_at<=current<intent.expires_at):raise ValueError()
            return intent
        except Exception:
            raise OperatorStorageRejected('Operator login intent unavailable') from None

    def commit_login(self,*,intent,issuer,subject,session_digest,session_id,csrf_token,now,expires_at,deadline):
        with self._tx() as cur:
            if (type(intent) is not LoginIntent or issuer!='https://accounts.google.com'
                    or not _aware(expires_at) or not _aware(deadline)
                    or deadline>min(intent.expires_at,expires_at)):raise ValueError()
            for v in (subject,session_id,csrf_token):_text(v)
            _hash(session_digest);_hash(intent.state_digest)
            subject_hash=self._index('subject',[issuer,subject])
            cur.execute('SELECT expires_at,key_id,nonce,ciphertext,claimed_at,completed_at '
                'FROM nexus_operator_v1.login_intents WHERE state_hash=%s FOR UPDATE',(intent.state_digest,))
            row=cur.fetchone()
            if row is None or row[4] is None or row[5] is not None or row[0]!=intent.expires_at:raise ValueError()
            stored=_intent(self._open('operator-login-intent',intent.state_digest,row[1:4]))
            if stored!=intent:raise ValueError()
            current=self._now(cur,now,deadline)
            approval_hash=None
            if intent.bootstrap:
                approval=intent.bootstrap
                if deadline>approval.expires_at or subject!=approval.expected_subject:raise ValueError()
                approval_hash=self._index('approval',[approval.approval_id])
                cur.execute('SELECT expires_at,consumed_at,key_id,nonce,ciphertext '
                    'FROM nexus_operator_v1.bootstrap WHERE approval_hash=%s FOR UPDATE',(approval_hash,))
                approved=cur.fetchone()
                current=self._now(cur,current,deadline)
                if (approved is None or approved[1] is not None or approved[0]!=approval.expires_at
                        or current>=approved[0]
                        or _approval(self._open('operator-bootstrap',approval_hash,approved[2:]))!=approval):raise ValueError()
                principal={'issuer':issuer,'subject':subject,'operator_id':approval.operator_id,
                    'clinic_id':approval.clinic_id,'calendar_id':approval.calendar_id,'google_link_authorized':True}
                clinic_hash=self._index('clinic',[approval.clinic_id])
                envelope=self._seal('operator-principal',subject_hash,principal)
                # PK + UNIQUE clinic guarantee one first admin across distinct
                # approvals too. No upsert can replace an existing principal.
                cur.execute('INSERT INTO nexus_operator_v1.principals '
                    '(subject_hash,clinic_hash,active,key_id,nonce,ciphertext) VALUES (%s,%s,TRUE,%s,%s,%s)',
                    (subject_hash,clinic_hash,*envelope))
            else:
                cur.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext '
                    'FROM nexus_operator_v1.principals WHERE subject_hash=%s FOR UPDATE',(subject_hash,))
                row=cur.fetchone();current=self._now(cur,current,deadline)
                if row is None or row[1] is not True:
                    logging.getLogger(__name__).warning('NEXUS_LOGIN principal_not_active_or_absent')
                    raise ValueError()
                principal=self._open('operator-principal',subject_hash,row[2:])
                if self._index('clinic',[principal['clinic_id']])!=bytes(row[0]):raise ValueError()
            if (type(principal) is not dict or set(principal)!={'issuer','subject','operator_id','clinic_id','calendar_id','google_link_authorized'}
                    or principal['issuer']!=issuer or principal['subject']!=subject
                    or type(principal['google_link_authorized']) is not bool):raise ValueError()
            if intent.previous_session_digest is not None:
                old=_hash(intent.previous_session_digest)
                cur.execute('SELECT subject_hash,expires_at,revoked,key_id,nonce,ciphertext '
                    'FROM nexus_operator_v1.sessions WHERE session_hash=%s FOR UPDATE',(old,))
                row=cur.fetchone();current=self._now(cur,current,deadline)
                if row is None or bytes(row[0])!=subject_hash or row[2] is not False or current>=row[1]:
                    logging.getLogger(__name__).warning('NEXUS_LOGIN previous_session_invalid')
                    raise ValueError()
                previous=_session(self._open('operator-session',old,row[3:]))
                if (previous.revoked or previous.context.expected_google_account!=subject
                        or previous.context.operator_id!=principal['operator_id']
                        or previous.context.clinic_id!=principal['clinic_id']):raise ValueError()
                cur.execute('UPDATE nexus_operator_v1.sessions SET revoked=TRUE WHERE session_hash=%s AND revoked=FALSE',(old,))
                if cur.rowcount!=1:raise ValueError()
            current=self._now(cur,current,deadline)
            context=OperatorContext(session_id,principal['operator_id'],principal['clinic_id'],principal['calendar_id'],subject,csrf_token,expires_at)
            record=AuthenticatedOperatorSession(context,current,False,principal['google_link_authorized'])
            envelope=self._seal('operator-session',session_digest,asdict(record))
            cur.execute('INSERT INTO nexus_operator_v1.sessions '
                '(session_hash,subject_hash,expires_at,revoked,key_id,nonce,ciphertext) VALUES (%s,%s,%s,FALSE,%s,%s,%s)',
                (session_digest,subject_hash,expires_at,*envelope))
            if approval_hash is not None:
                cur.execute('UPDATE nexus_operator_v1.bootstrap SET consumed_at=clock_timestamp() '
                    'WHERE approval_hash=%s AND consumed_at IS NULL',(approval_hash,))
                if cur.rowcount!=1:raise ValueError()
            cur.execute('UPDATE nexus_operator_v1.login_intents SET completed_at=clock_timestamp() '
                'WHERE state_hash=%s AND claimed_at IS NOT NULL AND completed_at IS NULL',(intent.state_digest,))
            if cur.rowcount!=1:raise ValueError()
            self._now(cur,current,deadline) # immediately before transaction COMMIT
        return record

    def load_session_by_digest(self,digest):
        with self._tx() as cur:
            _hash(digest)
            cur.execute('SELECT s.subject_hash,s.expires_at,s.revoked,s.key_id,s.nonce,s.ciphertext, '
                'p.key_id,p.nonce,p.ciphertext '
                'FROM nexus_operator_v1.sessions s JOIN nexus_operator_v1.principals p '
                'ON p.subject_hash=s.subject_hash WHERE s.session_hash=%s AND p.active=TRUE',(digest,))
            row=cur.fetchone();now=self._now(cur)
            if row is None or row[2] is not False or now>=row[1]:return None
            record=_session(self._open('operator-session',digest,row[3:6]))
            if (record.revoked or record.context.expires_at!=row[1]
                    or record.authenticated_at>now
                    or self._index('subject',['https://accounts.google.com',record.context.expected_google_account])!=bytes(row[0])):raise ValueError()
            principal=self._open('operator-principal',bytes(row[0]),row[6:9])
            if (type(principal) is not dict or principal.get('issuer')!='https://accounts.google.com'
                    or principal.get('subject')!=record.context.expected_google_account
                    or type(principal.get('google_link_authorized')) is not bool
                    or any(principal.get(k)!=getattr(record.context,k)
                           for k in ('operator_id','clinic_id','calendar_id'))):raise ValueError()
            return replace(record,google_link_authorized=(record.google_link_authorized
                           and principal['google_link_authorized']))

    def put_start(self,cookie_digest,csrf_digest,expires_at,now):
        with self._tx() as cur:
            _hash(cookie_digest);_hash(csrf_digest);self._now(cur,now,expires_at)
            cur.execute('INSERT INTO nexus_operator_v1.browser_starts (cookie_hash,csrf_hash,expires_at) VALUES (%s,%s,%s)',
                (cookie_digest,csrf_digest,expires_at))
            self._now(cur,now,expires_at)

    def consume_start(self,cookie_digest,csrf_digest,now):
        with self._tx() as cur:
            _hash(cookie_digest);_hash(csrf_digest)
            cur.execute('DELETE FROM nexus_operator_v1.browser_starts WHERE cookie_hash=%s AND csrf_hash=%s RETURNING expires_at',
                (cookie_digest,csrf_digest))
            row=cur.fetchone();current=self._now(cur,now)
            if row is None:raise ValueError()
        if not current<row[0]:raise OperatorStorageRejected('Operator browser challenge unavailable')
        return ConsumedStartChallenge(row[0])

    def put_callback(self,preauth_digest,state,now):
        with self._tx() as cur:
            _hash(preauth_digest)
            if type(state) is not BrowserCallbackState:raise ValueError()
            self._now(cur,now,state.expires_at)
            envelope=self._seal('operator-browser-callback',preauth_digest,asdict(state))
            cur.execute('INSERT INTO nexus_operator_v1.browser_callbacks '
                '(browser_hash,expires_at,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s,%s)',
                (preauth_digest,state.expires_at,*envelope))
            self._now(cur,now,state.expires_at)

    def load_callback(self,preauth_digest,now):
        with self._tx() as cur:
            _hash(preauth_digest)
            cur.execute('SELECT expires_at,key_id,nonce,ciphertext FROM nexus_operator_v1.browser_callbacks WHERE browser_hash=%s',(preauth_digest,))
            row=cur.fetchone();current=self._now(cur,now)
            if row is None or current>=row[0]:return None
            data=self._open('operator-browser-callback',preauth_digest,row[1:])
            if type(data) is not dict or set(data)!={'csrf_token','expires_at'}:raise ValueError()
            state=BrowserCallbackState(_text(data['csrf_token']),_date(data['expires_at']))
            if state.expires_at!=row[0]:raise ValueError()
            return state
