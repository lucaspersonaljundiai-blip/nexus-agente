"""Owner-approved private technical probe, not a patient booking or login.

Exactly one fixed fictional event and one refresh attempt. A private durable
approval is narrower than the ordinary CREATE policy, which stays disabled.
No HTTP endpoint, runtime grant, re-enrollment, READ change or notification.
Never rerun after a claim: reconcile the stored journal privately instead.
"""
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hmac
import http.client
import json
import os
from pathlib import Path
import secrets
import signal
import ssl
import sys
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nexus_integrado'))
from private_apply_test_read_policy import APPROVED_TEST_BINDING
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES, _TOKEN
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate, TestCalendarGrant, WriteIntent
from nexus_adaptacao.google_calendar_http_transport import GoogleCalendarHttpTransport

SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
CLIENT = '515421462722-5bu4h1jlq1qpjs2uslqvggfao4q7pv19.apps.googleusercontent.com'
APPROVAL = 'neo-private-one-event-20261114'
START = datetime(2026, 11, 14, 13, 0, tzinfo=timezone.utc)
END = START + timedelta(minutes=5)
TABLE = 'nexus_private_calendar_probe_v1.runs'
DDL = '''
CREATE SCHEMA nexus_private_calendar_probe_v1;
REVOKE ALL ON SCHEMA nexus_private_calendar_probe_v1 FROM PUBLIC;
CREATE TABLE nexus_private_calendar_probe_v1.runs (
 approval TEXT PRIMARY KEY CHECK(approval='neo-private-one-event-20261114'),
 intent_hash TEXT NOT NULL CHECK(length(intent_hash)=64),
 event_id TEXT NOT NULL CHECK(length(event_id)=64),
 opens_at TIMESTAMPTZ NOT NULL, closes_at TIMESTAMPTZ NOT NULL,
 owner_hash BYTEA NOT NULL CHECK(octet_length(owner_hash)=32),
 state TEXT NOT NULL CHECK(state IN ('refresh_claimed','response_retained','refreshed','write_claimed','applied','conflict','rejected','unknown')),
 response_key TEXT, response_nonce BYTEA, response_ciphertext BYTEA,
 result_reason TEXT, etag TEXT,
 CHECK(closes_at=opens_at+interval '20 minutes')
);
REVOKE ALL ON nexus_private_calendar_probe_v1.runs FROM PUBLIC;
CREATE FUNCTION nexus_private_calendar_probe_v1.guard() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Probe journal is retained'; END IF;
 IF (NEW.approval,NEW.intent_hash,NEW.event_id,NEW.opens_at,NEW.closes_at,NEW.owner_hash)
   IS DISTINCT FROM (OLD.approval,OLD.intent_hash,OLD.event_id,OLD.opens_at,OLD.closes_at,OLD.owner_hash)
 THEN RAISE EXCEPTION 'Immutable probe approval'; END IF;
 IF NOT ((OLD.state='refresh_claimed' AND NEW.state='response_retained')
 OR (OLD.state='response_retained' AND NEW.state='refreshed')
 OR (OLD.state='refreshed' AND NEW.state='write_claimed')
 OR (OLD.state='write_claimed' AND NEW.state IN ('applied','conflict','rejected','unknown')))
 THEN RAISE EXCEPTION 'Probe cannot be retried'; END IF;
 RETURN NEW; END $$;
CREATE TRIGGER immutable_probe BEFORE UPDATE OR DELETE ON nexus_private_calendar_probe_v1.runs
 FOR EACH ROW EXECUTE FUNCTION nexus_private_calendar_probe_v1.guard();
REVOKE ALL ON FUNCTION nexus_private_calendar_probe_v1.guard() FROM PUBLIC;
'''


def require(value):
    if value is not True:
        raise PermissionError('Private probe check rejected')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def receipt(phase):
    print('PRIVATE_CALENDAR_PROBE_PHASE ' + json.dumps(dict(approval=APPROVAL,
        phase=phase, observed_at=datetime.now(timezone.utc).isoformat())), flush=True)


def intent():
    return WriteIntent(APPROVED_TEST_BINDING[1], APPROVED_TEST_BINDING[2],
        'profissional-piloto', 'unidade-piloto', APPROVAL, APPROVAL, 'create', START, END)


@contextmanager
def deadline():
    require(signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0))
    previous = signal.getsignal(signal.SIGALRM)
    def expired(*args):
        raise TimeoutError('Private provider deadline')
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 15)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def refresh_once(old, secret):
    """One fixed-origin request with exact existing scopes; no SDK retry."""
    connection = None
    try:
        body = urlencode(dict(client_id=CLIENT, client_secret=secret,
            grant_type='refresh_token', refresh_token=old['refresh_token'],
            scope=' '.join(WRITE_SCOPES))).encode('ascii')
        with deadline():
            connection = http.client.HTTPSConnection('oauth2.googleapis.com',
                timeout=10, context=ssl.create_default_context())
            connection.set_debuglevel(0)
            connection.request('POST', '/token', body=body, headers={
                'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
            response = connection.getresponse()
            require(response.status == 200)
            raw = response.read(65537)
            require(len(raw) <= 65536)
            result = json.loads(raw, object_pairs_hook=_unique_object)
            require(type(result) is dict)
            return result
    finally:
        if connection is not None:
            connection.close()


def refreshed(old, response, now):
    require(type(response) is dict and response.get('token_type', '').lower() == 'bearer')
    scope = response.get('scope')
    require('scope' not in response or (type(scope) is str and len(scope.split()) == 2
        and set(scope.split()) == set(WRITE_SCOPES)))
    require(type(response.get('expires_in')) is int and 180 < response['expires_in'] <= 86400)
    access = response.get('access_token')
    refresh = response.get('refresh_token', old['refresh_token'])
    require(all(type(v) is str and _TOKEN.fullmatch(v) is not None for v in (access, refresh)))
    return dict(old, access_token=access, refresh_token=refresh,
        expires_at=(now + timedelta(seconds=response['expires_in'])).isoformat())


class PrivateProbe:
    def __init__(self, connect, cipher, index):
        self.connect, self.cipher, self.index = connect, cipher, index
        self.fields = dict(zip(('operator_id', 'clinic_id', 'calendar_id', 'google_account'), APPROVED_TEST_BINDING))
        self.pfields = dict(self.fields, professional_id='profissional-piloto', unit_id='unidade-piloto')
        self.vault = PostgresWriteCredentialVault(connect, cipher, index_key=index,
            clock=lambda: datetime.now(timezone.utc))
        self.binding = self.vault._binding_fields(self.fields)
        self.policy_hash = _digest(index, 'google-write-policy-binding-v1', list(self.pfields.values()))
        self.owner = secrets.token_bytes(32)
        self.i = intent()

    def custody(self, cur):
        cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',current_user='nexus_inbox_teste',"
            "session_user=current_user,(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())")
        require(cur.fetchone() == (True, True, True, True))
        for table in ('nexus_google_write_oauth_v1.credentials',
                'nexus_google_write_oauth_v1.credential_locks', 'nexus_google_write_policy_v1.policies'):
            cur.execute("SELECT relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),"
                "NOT has_table_privilege('nexus_pilot_runtime_v1',oid,'UPDATE,TRUNCATE,TRIGGER'),"
                "NOT has_any_column_privilege('nexus_pilot_runtime_v1',oid,'UPDATE') FROM pg_class WHERE oid=%s::regclass", (table,))
            require(cur.fetchone() == (True, True, True))
        cur.execute("SELECT t.tgenabled IN ('O','A'),NOT p.prosecdef,p.proowner=c.relowner "
            "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_proc p ON p.oid=t.tgfoid "
            "WHERE c.oid='nexus_google_write_policy_v1.policies'::regclass AND t.tgname='policy_revision' AND NOT t.tgisinternal")
        require(cur.fetchone() == (True, True, True))

    def principal(self, cur):
        sh = hmac.digest(self.index, canonical(['nexus-operator-index-v1', 'subject',
            ['https://accounts.google.com', self.fields['google_account']]]), 'sha256')
        cur.execute('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s FOR SHARE', (sh,))
        row = cur.fetchone()
        require(row is not None and row[0] is True)
        data = json.loads(self.cipher.open('operator-principal', sh, row[1:]), object_pairs_hook=_unique_object)
        expected = dict(issuer='https://accounts.google.com', subject=self.fields['google_account'],
            operator_id=self.fields['operator_id'], clinic_id=self.fields['clinic_id'],
            calendar_id=self.fields['calendar_id'], google_link_authorized=True)
        require(data == expected)

    def policy(self, cur, reference):
        cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,'
            'create_authorized,refresh_authorized,paused,revoked,key_id,nonce,ciphertext '
            'FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s FOR SHARE', (self.policy_hash,))
        row = cur.fetchone()
        require(row is not None and type(row[0]) is int and row[0] > 0)
        require(row[2:8] == (True, True, False, False, False, False))
        payload = json.loads(self.cipher.open('google-write-policy-v1', self.policy_hash, row[8:]), object_pairs_hook=_unique_object)
        require(type(payload) is dict and set(payload) == set(self.pfields) | {'policy_ref', 'consent_ref', 'credential_ref'})
        require(all(payload[k] == v for k, v in self.pfields.items()) and payload['credential_ref'] == reference.hex())
        require(all(type(payload[k]) is str and bool(payload[k]) for k in ('policy_ref', 'consent_ref')))
        return row

    def credential(self, cur):
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext '
            'FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR UPDATE', (self.binding,))
        row = cur.fetchone()
        data, reference, expiry = self.vault._decode_fields(self.fields, row)
        require(data.get('oauth_client_id') == CLIENT)
        return row, data, reference, expiry

    def now(self, cur):
        cur.execute('SELECT clock_timestamp()')
        return cur.fetchone()[0]

    def guard(self, cur, state):
        self.custody(cur)
        self.principal(cur)
        require(self.policy(cur, self.reference) == self.original_policy)
        cur.execute('SELECT intent_hash,event_id,opens_at,closes_at,owner_hash,state FROM ' + TABLE + ' WHERE approval=%s FOR UPDATE', (APPROVAL,))
        row = cur.fetchone()
        require(row is not None and (row[0], row[1], bytes(row[4]), row[5]) ==
            (self.i.fingerprint, self.i.event_id, self.owner, state))
        now = self.now(cur)
        require(row[2] <= now and now + timedelta(seconds=30) < row[3])
        cur.execute('SELECT owner_hash FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s FOR UPDATE', (self.binding,))
        require(cur.fetchone() == (self.owner,))
        return now

    def execute(self, secret):
        # Persist approval, immutable intent and refresh claim in one acknowledged
        # commit BEFORE any Google call. Existing schema/run means no automatic retry.
        with self.connect() as con, con.cursor() as cur:
            self.custody(cur)
            self.principal(cur)
            cur.execute('LOCK TABLE nexus_google_write_oauth_v1.credential_locks IN SHARE ROW EXCLUSIVE MODE')
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks)')
            require(cur.fetchone() == (True,))
            self.original, old, self.reference, expiry = self.credential(cur)
            self.original_policy = self.policy(cur, self.reference)
            now = self.now(cur)
            require(expiry <= now and self.original_policy[1] < now - timedelta(minutes=1))
            require(now + timedelta(minutes=20) < START)
            # No family-pilot refresh in progress or unresolved attempt.
            cur.execute("SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE state<>'CLOSED'),"
                "NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations)")
            require(cur.fetchone() == (True, True))
            cur.execute(DDL)
            cur.execute('INSERT INTO ' + TABLE + ' (approval,intent_hash,event_id,opens_at,closes_at,owner_hash,state) '
                "VALUES(%s,%s,%s,%s,%s,%s,'refresh_claimed')", (APPROVAL, self.i.fingerprint,
                self.i.event_id, now, now + timedelta(minutes=20), self.owner))
            cur.execute('INSERT INTO nexus_google_write_oauth_v1.credential_locks VALUES(%s,%s)', (self.binding, self.owner))
        receipt('refresh_claim_committed')
        # The persistent owned lock blocks normal WRITE reads, including crashes.
        with self.connect() as con, con.cursor() as cur:
            self.guard(cur, 'refresh_claimed')
            require(self.credential(cur)[0] == self.original)
            response = refresh_once(old, secret)
            # Retain the entire protected response before validating scopes or
            # accepting rotation. Unknown or malformed results keep the lock.
            envelope = self.cipher.seal('private-probe-response-v1', self.binding, canonical(response))
            cur.execute('UPDATE ' + TABLE + " SET state='response_retained',response_key=%s,response_nonce=%s,response_ciphertext=%s WHERE approval=%s AND state='refresh_claimed' RETURNING approval", (*envelope, APPROVAL))
            require(cur.fetchone() == (APPROVAL,))
        receipt('encrypted_response_retained')
        with self.connect() as con, con.cursor() as cur:
            now = self.guard(cur, 'response_retained')
            require(self.credential(cur)[0] == self.original)
            updated = refreshed(old, response, now)
            env = self.cipher.seal('google-write-credential-v1', self.binding + self.reference, canonical(updated))
            self.vault._decode_fields(self.fields, (*self.original[:2], *env))
            cur.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s '
                'WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash', (*env, self.binding, *self.original))
            require(cur.fetchone() == (self.binding,))
            cur.execute('UPDATE ' + TABLE + " SET state='refreshed' WHERE approval=%s AND state='response_retained' RETURNING approval", (APPROVAL,))
            require(cur.fetchone() == (APPROVAL,))
        receipt('write_credential_refresh_committed')
        with self.connect() as con, con.cursor() as cur:
            now = self.guard(cur, 'refreshed')
            _, data, _, expiry = self.credential(cur)
            require(data == updated and expiry > now + timedelta(minutes=2))
            cur.execute('UPDATE ' + TABLE + " SET state='write_claimed' WHERE approval=%s AND state='refreshed' RETURNING closes_at", (APPROVAL,))
            closes = cur.fetchone()[0]
        receipt('single_event_claim_committed')
        # One private, exact-event authority; no OperatorContext is fabricated.
        with self.connect() as con, con.cursor() as cur:
            self.guard(cur, 'write_claimed')
            require(self.credential(cur)[1] == updated)
            grant = TestCalendarGrant(self.i.clinic_id, self.i.calendar_id, self.i.professional_id,
                self.i.unit_id, min(expiry, closes), data['access_token'], WRITE_SCOPES, True)
            wire = GoogleCalendarHttpTransport(grant, enabled=True)
            def transport(request):
                self.guard(cur, 'write_claimed')
                require(request.method in ('GET', 'POST'))
                with deadline():
                    return wire(request)
            def prewrite(i):
                self.guard(cur, 'write_claimed')
                return i == self.i
            candidate = CalendarWriteCandidate(grant, transport=transport,
                clock=lambda: datetime.now(timezone.utc), prewrite_check=prewrite)
            result = candidate.attempt(self.i)
            # Independent GET after the response is required to claim success.
            if result.state == 'applied':
                result = candidate.reconcile(self.i)
            cur.execute('UPDATE ' + TABLE + " SET state=%s,result_reason=%s,etag=%s WHERE approval=%s AND state='write_claimed' RETURNING approval",
                (result.state, result.reason, result.etag, APPROVAL))
            require(cur.fetchone() == (APPROVAL,))
            if result.state in ('applied', 'conflict', 'rejected'):
                cur.execute('DELETE FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash', (self.binding, self.owner))
                require(cur.fetchone() == (self.binding,))
        return dict(outcome=result.state, reason=result.reason, refresh_committed=True,
            event_verified=result.state == 'applied', journal_committed=True,
            general_create_enabled=False, notifications=False, read_modified=False)


def main():
    stage = 'inputs'
    try:
        require(sys.argv[1:] == ['--execute-owner-approved-one-event'])
        require(os.environ.get('RENDER_SERVICE_ID') == SERVICE)
        require(os.environ.pop('NEXUS_GOOGLE_CLIENT_ID') == CLIENT)
        secret = os.environ.pop('NEXUS_GOOGLE_CLIENT_SECRET')
        require(type(secret) is str and 1 <= len(secret) <= 4096)
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption = base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'), validate=True)
        index = base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'), validate=True)
        require(len(encryption) == len(index) == 32 and encryption != index)
        class Provider:
            def active(self): return 'render-v1', encryption
            def get(self, key):
                require(key == 'render-v1')
                return encryption
        import psycopg
        def connect():
            return psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256',
                connect_timeout=5, autocommit=False,
                options='-c search_path=pg_catalog,public -c statement_timeout=5000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=60000')
        stage = 'private_probe'
        result = PrivateProbe(connect, EnvelopeCipher(Provider()), index).execute(secret)
    except Exception:
        result = dict(outcome='UNCONFIRMED_DO_NOT_RETRY', stage=stage,
            reconciliation_required=True, general_create_enabled=False, notifications=False)
    print('PRIVATE_CALENDAR_PROBE ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['outcome'] == 'applied' else 1


if __name__ == '__main__':
    raise SystemExit(main())
