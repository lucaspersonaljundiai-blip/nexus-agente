"""Private READ ONLY binding inspection. No consent, DDL, token refresh or START.

The existing approved test binding is parsed as a literal, never imported: that
older script also contains an apply-capable entry point. Only fingerprint and
allowlisted booleans leave this process. A fingerprint is NOT authorization.
"""
import ast
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'nexus_integrado'))
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _binding, _digest, _json, _unique_object
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault

SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
DATABASE = 'nexus_whatsapp_inbox_teste'
OWNER = 'nexus_inbox_teste'
RUN_ID = 'nia-pilot-20261114-v1'  # proposed identifier only; no opening time
BINDING_PATH = 'scripts/private_apply_test_read_policy.py'
BINDING_SHA256 = '6792557b6f37151de85e41fedd470af20236caa3ff58cc64ca76bf106ae3a3f2'
ACL_PATH = 'tools/twohour_pg_validation/activation/CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql'
ACL_SHA256 = '07ce1c89048279a31fceb07f31416e6faa3a58ff5615bdab4e476b9586f9758c'


def forbidden_connect():
    raise PermissionError('Storage methods must not open secondary transactions')


def load_binding(root=ROOT):
    raw = (root / BINDING_PATH).read_bytes()
    if hashlib.sha256(raw).hexdigest() != BINDING_SHA256:
        raise ValueError('Binding source changed')
    values = [ast.literal_eval(n.value) for n in ast.parse(raw).body
              if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and
              t.id == 'APPROVED_TEST_BINDING' for t in n.targets)]
    if len(values) != 1 or type(values[0]) is not tuple or len(values[0]) != 4:
        raise ValueError('Ambiguous binding')
    if hashlib.sha256((root / ACL_PATH).read_bytes()).hexdigest() != ACL_SHA256:
        raise ValueError('ACL source changed')
    return dict(zip(('operator_id', 'clinic_id', 'calendar_id', 'google_account'), values[0]))


def decode(cipher, purpose, locator, row):
    raw = cipher.open(purpose, locator, row)
    if len(raw) > 65536:
        raise ValueError('Oversized payload')
    return json.loads(raw, object_pairs_hook=_unique_object)


def read_credential(cipher, locator, row, fields, now):
    data = decode(cipher, 'tokens', locator, row)
    required = {'clinic_id', 'calendar_id', 'google_account', 'access_token',
                'refresh_token', 'expires_at', 'granted_scopes'}
    if type(data) is not dict or set(data) != required:
        raise ValueError('Malformed READ payload')
    if any(data[k] != fields[k] for k in ('clinic_id', 'calendar_id', 'google_account')):
        raise ValueError('Foreign READ identity')
    if data['granted_scopes'] != ['https://www.googleapis.com/auth/calendar.events.readonly', 'openid']:
        raise ValueError('Foreign READ scopes')
    if any(type(data[k]) is not str or not 32 <= len(data[k]) <= 4096 or
           any(not 33 <= ord(c) <= 126 for c in data[k]) for k in ('access_token', 'refresh_token')):
        raise ValueError('Malformed tokens')
    expiry = datetime.fromisoformat(data['expires_at'])
    if expiry.tzinfo is None:
        raise ValueError('Naive expiry')
    return expiry > now + timedelta(minutes=2)


def fingerprint(fields, group):
    if type(group) is not bytes or len(group) != 32:
        raise ValueError('Malformed group')
    return hashlib.sha256(_json(['nexus-pilot-scope-plan-v1', RUN_ID,
        fields['clinic_id'], group.hex(), BINDING_SHA256, ACL_SHA256])).hexdigest()


def inspect(cur, cipher, index, fields):
    now = datetime.now(timezone.utc)
    group = _binding(VerifiedAccountBinding(fields['clinic_id'], fields['calendar_id'], fields['google_account']), index)
    store = PostgresOperatorLoginStore(forbidden_connect, cipher, index_key=index)
    vault = PostgresWriteCredentialVault(forbidden_connect, cipher, index_key=index, clock=lambda: now)
    checks = {}
    subject = store._index('subject', ['https://accounts.google.com', fields['google_account']])
    cur.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s', (subject,))
    principal = cur.fetchone()
    expected = dict(issuer='https://accounts.google.com', subject=fields['google_account'],
                    operator_id=fields['operator_id'], clinic_id=fields['clinic_id'],
                    calendar_id=fields['calendar_id'], google_link_authorized=True)
    checks['principal_matches_active_approved_binding'] = bool(principal and principal[1] is True and
        hmac.compare_digest(bytes(principal[0]), store._index('clinic', [fields['clinic_id']])) and
        decode(cipher, 'operator-principal', subject, principal[2:]) == expected)
    cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s', (group,))
    row = cur.fetchone()
    checks['read_credential_present'] = row is not None
    checks['read_access_token_current'] = read_credential(cipher, group, row, fields, now) if row else False
    # Decoding validates identity and scopes independently of token expiry.
    checks['read_credential_binding_verified'] = row is not None
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s)', (group,))
    checks['read_enrollment_unlocked'] = cur.fetchone() == (True,)
    wh = vault._binding_fields(fields)
    cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s', (wh,))
    row = cur.fetchone()
    reference = None
    if row:
        data, reference, expiry = vault._decode_fields(fields, row)
        checks['write_access_token_current'] = expiry > now + timedelta(minutes=2)
        del data
    else:
        checks['write_access_token_current'] = False
    checks['write_credential_binding_verified'] = row is not None
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s)', (wh,))
    checks['write_enrollment_unlocked'] = cur.fetchone() == (True,)
    rh = _digest(index, 'calendar-read-policy-binding', list(fields.values()))
    cur.execute("SELECT valid_until>clock_timestamp(),read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s", (rh,))
    row = cur.fetchone()
    scope = dict(fields, professional_id='profissional-piloto', unit_id='unidade-piloto')
    checks['read_policy_binding_verified'] = bool(row and decode(cipher, 'calendar-read-policy', rh, row[5:]) == dict(scope, calendar_timezone='America/Sao_Paulo'))
    checks['read_policy_current_and_enabled'] = bool(row and row[:5] == (True, True, True, False, False))
    ph = _digest(index, 'google-write-policy-binding-v1', list(scope.values()))
    cur.execute("SELECT valid_until>clock_timestamp(),write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s", (ph,))
    row = cur.fetchone()
    payload = decode(cipher, 'google-write-policy-v1', ph, row[9:]) if row else None
    checks['write_policy_binding_verified'] = bool(type(payload) is dict and
        set(payload) == set(scope) | {'policy_ref','consent_ref','credential_ref'} and
        all(payload[k] == v for k,v in scope.items()) and reference is not None and
        payload['credential_ref'] == reference.hex())
    checks['write_policy_current'] = bool(row and row[0] is True)
    checks['write_action_flags_all_disabled'] = bool(row and row[3:7] == (False,False,False,False))
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window_history WHERE run_id=%s) AND NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE active_run_id=%s) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals WHERE run_id=%s)', (RUN_ID,)*3)
    checks['proposed_run_unused'] = cur.fetchone() == (True,)
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals)')
    checks['private_approvals_still_empty'] = cur.fetchone() == (True,)
    cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp() AND opens_at<clock_timestamp()+interval '30 seconds')")
    checks['no_current_or_imminent_window'] = cur.fetchone() == (True,)
    # Inventory only: existence does not establish correct service scope or custody.
    cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_operator_pilot_scope_v1.scopes), EXISTS(SELECT 1 FROM nexus_approved_service_config_v1.heads)')
    scope_exists, config_exists = cur.fetchone()
    required = ('principal_matches_active_approved_binding','read_credential_binding_verified',
                'write_credential_binding_verified','read_enrollment_unlocked','write_enrollment_unlocked',
                'read_policy_binding_verified','write_policy_binding_verified','proposed_run_unused',
                'private_approvals_still_empty','write_action_flags_all_disabled','no_current_or_imminent_window')
    eligible = all(checks[k] for k in required)
    return dict(checks=checks, binding_eligible_for_acl_proposal=eligible,
        plan_fingerprint=fingerprint(fields, group) if eligible else None,
        proposed_run_id=RUN_ID, scope_rows_exist=scope_exists, service_config_heads_exist=config_exists,
        service_scope_verified=False, custody_approved=False, pilot_started=False,
        provider_called=False, tokens_refreshed=False)


def main():
    result = dict(status='NOT_VERIFIED', read_only=True, provider_called=False, pilot_started=False)
    stage = 'inputs'
    con = None
    try:
        if sys.argv[1:] != ['--inspect-next-pilot-scope-only'] or os.environ.get('RENDER_SERVICE_ID') != SERVICE:
            raise PermissionError()
        fields = load_binding()
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption = base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'), validate=True)
        index = base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'), validate=True)
        for name in list(os.environ):
            if name.startswith(('PILOT_', 'NEXUS_')):
                os.environ.pop(name, None)
        if len(encryption) != 32 or len(index) != 32 or hmac.compare_digest(encryption, index):
            raise ValueError()
        class Provider:
            def active(self):
                return 'render-v1', encryption
            def get(self, key_id):
                if key_id != 'render-v1':
                    raise ValueError()
                return encryption
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg = conninfo_to_dict(dsn)
        if (cfg.get('dbname') != DATABASE or cfg.get('user') != OWNER or
            cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a', 'dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or
            cfg.get('service') or cfg.get('hostaddr')):
            raise PermissionError()
        stage = 'read_only_connection'
        con = psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256', connect_timeout=5,
            autocommit=False, options='-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=15000')
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('transaction_read_only')='on' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())", (DATABASE, OWNER))
            if cur.fetchone() != (True,):
                raise PermissionError()
            stage = 'protected_binding_inspection'
            result.update(inspect(cur, EnvelopeCipher(Provider()), index, fields))
        con.rollback()
        result['status'] = 'READ_ONLY_SCOPE_PLAN_INSPECTED'
    except Exception as error:
        result.update(stage=stage, error_type=type(error).__name__, sqlstate=getattr(error, 'sqlstate', None))
    finally:
        if con is not None:
            try:
                con.rollback()
                con.close()
            except Exception:
                result['status'] = 'NOT_VERIFIED'
    print('NEXT_PILOT_SCOPE_PLAN ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['status'] == 'READ_ONLY_SCOPE_PLAN_INSPECTED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
