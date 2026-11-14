"""Independent, private read-only receipt after the one-event probe."""
import base64
from datetime import datetime, timezone, timedelta
import json
import os

from private_calendar_probe_once import PrivateProbe, SERVICE, APPROVAL, intent, TABLE, require
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher


def inspect(connect, cipher, index):
    p = PrivateProbe(connect, cipher, index)
    with connect() as con, con.cursor() as cur:
        cur.execute('SET TRANSACTION READ ONLY')
        p.custody(cur)
        cur.execute('SELECT intent_hash,event_id,opens_at,closes_at,state,result_reason,'
            'response_key IS NOT NULL AND response_nonce IS NOT NULL AND response_ciphertext IS NOT NULL '
            'FROM ' + TABLE + ' WHERE approval=%s', (APPROVAL,))
        row = cur.fetchone()
        i = intent()
        require(row is not None and row[:2] == (i.fingerprint, i.event_id))
        require(row[3] - row[2] == timedelta(minutes=20))
        cur.execute('SELECT count(*) FROM ' + TABLE)
        require(cur.fetchone() == (1,))
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s)', (p.binding,))
        unlocked = cur.fetchone() == (True,)
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext '
            'FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s', (p.binding,))
        _, reference, expiry = p.vault._decode_fields(p.fields, cur.fetchone())
        cur.execute('SELECT valid_until<clock_timestamp(),create_authorized,refresh_authorized,paused,revoked '
            'FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s', (p.policy_hash,))
        policy = cur.fetchone()
        require(policy == (True, False, False, False, False))
        # This is independent DB evidence, not a second claim of Google I/O.
        return dict(outcome='PRIVATE_PROBE_PERSISTENCE_VERIFIED', single_run=True,
            immutable_intent_matches=True, state=row[4], provider_reason=row[5],
            encrypted_response_retained=row[6], credential_lock_absent=unlocked,
            refreshed_credential_current=expiry>datetime.now(timezone.utc)+timedelta(minutes=2),
            general_create_enabled=False, general_refresh_enabled=False,
            approval_opens_at=row[2].isoformat(), approval_closes_at=row[3].isoformat(),
            database_written=False, provider_called=False)


def main():
    try:
        require(os.environ.get('RENDER_SERVICE_ID') == SERVICE)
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
                options='-c default_transaction_read_only=on -c statement_timeout=5000')
        result = inspect(connect, EnvelopeCipher(Provider()), index)
    except Exception:
        result = dict(outcome='NOT_VERIFIED', database_written=False, provider_called=False)
    print('PRIVATE_CALENDAR_PROBE_INSPECTION ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['outcome'] == 'PRIVATE_PROBE_PERSISTENCE_VERIFIED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
