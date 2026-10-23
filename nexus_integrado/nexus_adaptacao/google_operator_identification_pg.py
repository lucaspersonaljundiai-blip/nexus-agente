"""Durable identification adapter; no DDL execution, issuer or administrator grant.

Provisioning supervisors/challenges is a separately authorized administrative
operation. Runtime never inserts either. Do not retry uncertain commits.
"""
from dataclasses import asdict
from .google_operator_login_pg import (
    PostgresOperatorLoginStore, OperatorStorageRejected, _hash, _date, _intent,
)
from .google_operator_identification import SupervisorChallenge, IdentificationIntent, _challenge

SCHEMA_SQL='''
CREATE SCHEMA nexus_identification_v1;
CREATE TABLE nexus_identification_v1.supervisors (
 supervisor_hash BYTEA PRIMARY KEY CHECK(octet_length(supervisor_hash)=32),
 active BOOLEAN NOT NULL,
 lock_marker BOOLEAN NOT NULL DEFAULT FALSE CHECK(lock_marker=FALSE)
);
CREATE TABLE nexus_identification_v1.challenges (
 challenge_hash BYTEA PRIMARY KEY CHECK(octet_length(challenge_hash)=32),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 browser_hash BYTEA NOT NULL CHECK(octet_length(browser_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE,
 claimed_at TIMESTAMPTZ, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_identification_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK(octet_length(state_hash)=32),
 challenge_hash BYTEA UNIQUE NOT NULL REFERENCES nexus_identification_v1.challenges(challenge_hash),
 preauth_hash BYTEA NOT NULL CHECK(octet_length(preauth_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, claimed_at TIMESTAMPTZ,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE INDEX identification_challenges_expiry ON nexus_identification_v1.challenges(expires_at);
CREATE INDEX identification_intents_expiry ON nexus_identification_v1.intents(expires_at);
'''


def _supervision(data):
    if type(data) is not dict or set(data)!=set(SupervisorChallenge.__dataclass_fields__):raise ValueError()
    data=dict(data)
    for k in ('challenge_digest','browser_digest'):data[k]=_hash(bytes.fromhex(data[k]))
    for k in ('created_at','expires_at'):data[k]=_date(data[k])
    return SupervisorChallenge(**data)


class PostgresOperatorIdentificationStore:
    def __init__(self,connect,cipher,*,index_key):
        self._storage=PostgresOperatorLoginStore(connect,cipher,index_key=index_key)
    def __repr__(self):return 'PostgresOperatorIdentificationStore(<injected dependencies>)'

    def _locked_challenge(self,cur,challenge,browser):
        _hash(challenge);_hash(browser)
        # Same lock order in every method. Supervisor deactivation serializes
        # against claims/callbacks; revoked challenges are never reactivated.
        cur.execute('SELECT c.browser_hash,c.expires_at,c.revoked,c.claimed_at,'
            'c.key_id,c.nonce,c.ciphertext,s.active,c.supervisor_hash '
            'FROM nexus_identification_v1.challenges c '
            'JOIN nexus_identification_v1.supervisors s ON s.supervisor_hash=c.supervisor_hash '
            'WHERE c.challenge_hash=%s FOR UPDATE OF s,c',(challenge,))
        row=cur.fetchone()
        if row is None or bytes(row[0])!=browser:raise ValueError()
        record=_supervision(self._storage._open('identification-supervisor',challenge,row[4:7]))
        if (record.challenge_digest!=challenge or record.browser_digest!=browser
                or record.expires_at!=row[1]
                or self._storage._index('identification-supervisor',[record.reference])!=bytes(row[8])):raise ValueError()
        return row,record

    def claim_supervisor(self,challenge,browser,now):
        with self._storage._tx() as cur:
            row,record=self._locked_challenge(cur,challenge,browser)
            current=self._storage._now(cur,now,record.expires_at)
            _challenge(record,challenge,browser,current)
            if row[2] is not False or row[3] is not None or row[7] is not True:raise ValueError()
            cur.execute('UPDATE nexus_identification_v1.challenges SET claimed_at=clock_timestamp() '
                'WHERE challenge_hash=%s AND claimed_at IS NULL RETURNING challenge_hash',(challenge,))
            if cur.fetchone() is None:raise ValueError()
            self._storage._now(cur,current,record.expires_at)
        return record

    def put_identification(self,record,now):
        with self._storage._tx() as cur:
            if type(record) is not IdentificationIntent:raise ValueError()
            intent,a=record.login,record.supervision
            row,stored=self._locked_challenge(cur,a.challenge_digest,a.browser_digest)
            deadline=min(intent.expires_at,a.expires_at)
            current=self._storage._now(cur,now,deadline)
            _challenge(stored,a.challenge_digest,a.browser_digest,current)
            if (stored!=a or row[2] is not False or row[3] is None or row[7] is not True
                    or intent.bootstrap is not None or intent.previous_session_digest is not None
                    or intent.profile!='nexus-google-operator-login-v1'
                    or not intent.created_at<=current<intent.expires_at):raise ValueError()
            for d in (intent.state_digest,intent.preauth_digest,intent.csrf_digest):_hash(d)
            envelope=self._storage._seal('identification-intent',intent.state_digest,asdict(record))
            cur.execute('INSERT INTO nexus_identification_v1.intents '
                '(state_hash,challenge_hash,preauth_hash,csrf_hash,expires_at,key_id,nonce,ciphertext) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                (intent.state_digest,a.challenge_digest,intent.preauth_digest,intent.csrf_digest,deadline,*envelope))
            self._storage._now(cur,current,deadline)

    def take_identification(self,state,preauth,csrf,challenge,browser,now):
        with self._storage._tx() as cur:
            for d in (state,preauth,csrf):_hash(d)
            row,a=self._locked_challenge(cur,challenge,browser)
            current=self._storage._now(cur,now)
            cur.execute('UPDATE nexus_identification_v1.intents SET claimed_at=clock_timestamp() '
                'WHERE state_hash=%s AND challenge_hash=%s AND preauth_hash=%s AND csrf_hash=%s '
                'AND claimed_at IS NULL RETURNING expires_at,key_id,nonce,ciphertext',
                (state,challenge,preauth,csrf))
            intent_row=cur.fetchone()
            if intent_row is None:raise ValueError()
            current=self._storage._now(cur,current)
        # Correctly bound expired/revoked state is burned before denial. Foreign
        # browser/state/CSRF cannot burn the legitimate intent. No provider here.
        try:
            _challenge(a,challenge,browser,current)
            if row[2] is not False or row[3] is None or row[7] is not True:raise ValueError()
            data=self._storage._open('identification-intent',state,intent_row[1:])
            if type(data) is not dict or set(data)!={'login','supervision'}:raise ValueError()
            intent=_intent(data['login']);stored=_supervision(data['supervision'])
            if (stored!=a or intent.state_digest!=state or intent.preauth_digest!=preauth
                    or intent.csrf_digest!=csrf or intent.bootstrap is not None
                    or intent.previous_session_digest is not None
                    or intent.profile!='nexus-google-operator-login-v1'
                    or intent_row[0]!=min(intent.expires_at,a.expires_at)
                    or not intent.created_at<=current<intent_row[0]):raise ValueError()
            return IdentificationIntent(intent,a)
        except Exception:
            raise OperatorStorageRejected('Identification intent unavailable') from None
