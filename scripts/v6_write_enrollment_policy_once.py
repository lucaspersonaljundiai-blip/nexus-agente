"""Private INSERT-only enrollment policy after explicit Google WRITE consent.

No DDL, provider request, token decryption/copy, legacy policy change, CREATE
or refresh permission. Existing host keys/config must be held privately.
NEXUS_V6_WRITE_ENROLLMENT_APPROVED=YES enables this single operation.
"""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from .v6_google_storage_metadata_probe import approved_dsn, DATABASE

REFERENCE = 'user-v6-google-write-consent-20261116'
FIELDS = ('operator_id', 'clinic_id', 'calendar_id', 'google_account',
          'professional_id', 'unit_id')


def enrollment_payload(environ):
    from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
    from nexus_integrado.nexus_adaptacao.google_write_storage_profile import storage_profile
    rows = json.loads(environ['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'], object_pairs_hook=_unique_object)
    if (type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict
            or set(rows[0]) != set(FIELDS) | {'enrollment_reference'}
            or any(type(v) is not str or not 1 <= len(v) <= 250
                   or any(not 33 <= ord(c) <= 126 for c in v) for v in rows[0].values())):
        raise ValueError('Exact single enrollment required')
    fields = {k: rows[0][k] for k in FIELDS}
    key = base64.b64decode(environ['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'], validate=True)
    index = base64.b64decode(environ['NEXUS_GOOGLE_INDEX_KEY_B64'], validate=True)
    if len(key) != 32 or len(index) != 32 or key == index:
        raise ValueError('Existing independent keys required')
    class Keys:
        def active(self): return 'render-v1', key
        def get(self, key_id):
            if key_id != 'render-v1': raise ValueError()
            return key
    cipher = EnvelopeCipher(Keys())
    p = storage_profile('v6-isolated-v1')
    binding = _digest(index, p.domain('write-credential-binding-v1'),
                      [fields[k] for k in FIELDS[:4]])
    enrollment = _digest(index, p.domain('write-enrollment-metadata-v1'), [rows[0]['enrollment_reference']])
    credential = _digest(index, p.domain('write-credential-reference-v1'),
                         [binding.hex(), enrollment.hex()]).hex()
    locator = _digest(index, p.domain('google-write-policy-binding-v1'), list(fields.values()))
    data = fields | {'policy_ref': REFERENCE, 'consent_ref': REFERENCE, 'credential_ref': credential}
    envelope = cipher.seal(p.domain('google-write-policy-v1'), locator,
                           json.dumps(data, sort_keys=True, separators=(',', ':')).encode())
    return locator, envelope


def provision_once(connect, environ, *, approved=False):
    if approved is not True:
        return 'DENIED_NO_APPROVAL'
    conn = None
    committing = False
    try:
        locator, envelope = enrollment_payload(environ)
        conn = connect()
        if getattr(conn, 'autocommit', None) is not False: raise ValueError()
        with conn.cursor() as cur:
            cur.execute('SELECT current_database()=%s,current_user=%s,session_user=current_user',
                        (DATABASE, 'nexus_inbox_teste'))
            if cur.fetchone() != (True, True, True): raise ValueError()
            cur.execute('LOCK TABLE nexus_v6_google_write_policy_v1.policies, '
                        'nexus_v6_google_write_oauth_v1.credentials, '
                        'nexus_v6_google_write_oauth_v1.credential_locks, '
                        'nexus_v6_google_write_oauth_v1.intents IN SHARE ROW EXCLUSIVE MODE')
            cur.execute('SELECT (SELECT count(*) FROM nexus_v6_google_write_policy_v1.policies),'
                        '(SELECT count(*) FROM nexus_v6_google_write_oauth_v1.credentials),'
                        '(SELECT count(*) FROM nexus_v6_google_write_oauth_v1.credential_locks),'
                        '(SELECT count(*) FROM nexus_v6_google_write_oauth_v1.intents),clock_timestamp()')
            row = cur.fetchone()
            if row is None or row[:4] != (0, 0, 0, 0): raise ValueError()
            now = row[4]
            if not isinstance(now, datetime) or now.tzinfo is None: raise ValueError()
            expiry = now + timedelta(hours=24)
            cur.execute('INSERT INTO nexus_v6_google_write_policy_v1.policies '
                        '(binding_hash,revision,valid_until,write_enrollment_authorized,clinic_write_consented,'
                        'create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,'
                        'key_id,nonce,ciphertext) VALUES (%s,1,%s,TRUE,TRUE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,%s,%s,%s) '
                        'RETURNING revision,valid_until,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized',
                        (locator, expiry, *envelope))
            ack = cur.fetchone()
            if (ack is None or type(ack[0]) is not int or ack[0] < 1
                    or ack[1:] != (expiry, False, False, False, False)): raise ValueError()
        committing = True
        conn.commit()
        return 'V6_ENROLLMENT_ONLY_POLICY_COMMIT_ACK'
    except Exception:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
        return 'UNKNOWN_NO_RETRY' if committing else 'DENIED_OR_ROLLED_BACK'
    finally:
        if conn is not None:
            try: conn.close()
            except Exception: pass


def main():
    env = os.environ
    if (env.get('NEXUS_V6_WRITE_ENROLLMENT_APPROVED') != 'YES'
            or not approved_dsn(env.get('NEXUS_CATALOG_DATABASE_URL'))):
        result = 'DENIED_NO_APPROVAL'
    else:
        import psycopg
        def connect():
            return psycopg.connect(env['NEXUS_CATALOG_DATABASE_URL'], autocommit=False,
                sslmode='require', require_auth='scram-sha-256', connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000')
        result = provision_once(connect, env, approved=True)
    print(json.dumps({'status': result}))
    return 0 if result == 'V6_ENROLLMENT_ONLY_POLICY_COMMIT_ACK' else 2


if __name__ == '__main__':
    raise SystemExit(main())
