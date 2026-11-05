"""Private refresh of one existing READ grant; inspection is the default.

No consent enrollment, new scope, calendar write, role grant, or automatic retry.
Uses the already reviewed, temporary administrative Shell credential custody.
"""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import signal
import sys

import activate_continuous_read as admin

TOKEN_URL = 'https://oauth2.googleapis.com/token'
SCOPES = ['https://www.googleapis.com/auth/calendar.events.readonly', 'openid']
FIELDS = {'clinic_id', 'calendar_id', 'google_account', 'access_token',
          'refresh_token', 'expires_at', 'granted_scopes'}
TOKEN_CUSTODY = """SELECT
 c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=%s),
 has_table_privilege(%s,c.oid,'UPDATE,DELETE,TRUNCATE'),
 has_any_column_privilege(%s,c.oid,'UPDATE'),
 pg_has_role(%s,c.relowner,'MEMBER')
 FROM pg_catalog.pg_class c WHERE c.oid='nexus_oauth_v1.tokens'::regclass"""
TOKEN_SELECT = ("SELECT t.key_id,t.nonce,t.ciphertext,t.created_at "
                "FROM nexus_oauth_v1.tokens t WHERE t.binding_hash=%s "
                "AND NOT EXISTS (SELECT 1 FROM nexus_oauth_v1.enrollment_locks l "
                "WHERE l.binding_hash=t.binding_hash)")
TOKEN_UPDATE = ("UPDATE nexus_oauth_v1.tokens t SET key_id=%s,nonce=%s,ciphertext=%s "
                "WHERE t.binding_hash=%s AND t.key_id=%s AND t.nonce=%s "
                "AND t.ciphertext=%s AND t.created_at=%s "
                "AND NOT EXISTS (SELECT 1 FROM nexus_oauth_v1.enrollment_locks l "
                "WHERE l.binding_hash=t.binding_hash) "
                "RETURNING t.key_id,t.nonce,t.ciphertext,t.created_at")
FENCE_CHECK = ("SELECT NOT EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.fences "
               "WHERE group_id=%s AND state<>'CLOSED'), "
               "NOT EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s)")
FENCE_LOCK = ('LOCK TABLE nexus_pilot_refresh_v1.fences, '
              'nexus_pilot_refresh_v1.operations IN SHARE MODE')


class ProviderRejected(Exception):
    """Known HTTP rejection with a fixed, non-sensitive reason."""
    def __init__(self, reauth=False):
        self.reauth = reauth


def token_string(value):
    return (type(value) is str and 32 <= len(value) <= 4096
            and all(33 <= ord(c) <= 126 for c in value))


def token_data(row, cipher, locator, binding):
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    admin.require(row is not None and len(row) == 4)
    raw = cipher.open('tokens', locator, row[:3])
    admin.require(type(raw) is bytes and len(raw) <= 65536)
    data = json.loads(raw, object_pairs_hook=_unique_object)
    admin.require(type(data) is dict and set(data) == FIELDS)
    admin.require(all(data[key] == binding[key] and type(data[key]) is str
                      for key in ('clinic_id', 'calendar_id', 'google_account')))
    admin.require(data['granted_scopes'] == SCOPES
                  and type(data['granted_scopes']) is list)
    admin.require(all(token_string(data[key]) for key in ('access_token', 'refresh_token')))
    admin.require(type(data['expires_at']) is str)
    expiry = datetime.fromisoformat(data['expires_at'])
    admin.require(expiry.tzinfo is not None and expiry.utcoffset() is not None)
    admin.require(type(row[3]) is datetime and row[3].tzinfo is not None
                  and row[3].utcoffset() is not None)
    return data, expiry


def custody(cur):
    admin.custody(cur, render_shell=True)
    cur.execute(TOKEN_CUSTODY, (admin.SHELL_OWNER, admin.RUNTIME, admin.RUNTIME, admin.RUNTIME))
    admin.require(cur.fetchone() == (True, False, False, False))


def fence_clear(cur, locator):
    # UNKNOWN remains blocked regardless of expired authority or zero operations.
    # This executor never closes or otherwise mutates a shared refresh fence.
    cur.execute(FENCE_CHECK, (locator, locator))
    admin.require(cur.fetchone() == (True, True))


def exchange_once(*, client_id, client_secret, refresh_token):
    """Single bounded HTTPS POST; no proxy, redirect, retries or logged bodies."""
    import requests
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    with requests.Session() as session:
        session.trust_env = False
        session.mount('https://', requests.adapters.HTTPAdapter(max_retries=0))
        with session.post(TOKEN_URL, data={
                'client_id': client_id, 'client_secret': client_secret,
                'grant_type': 'refresh_token', 'refresh_token': refresh_token},
                allow_redirects=False, timeout=(5, 10), stream=True) as response:
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                raw.extend(chunk)
                admin.require(len(raw) <= 65536)
            data = json.loads(bytes(raw), object_pairs_hook=_unique_object)
            admin.require(type(data) is dict)
            if response.status_code in (400, 401, 403):
                raise ProviderRejected(reauth=data.get('error') == 'invalid_grant')
            admin.require(response.status_code == 200)
            return data


def refresh(conn, *, cipher, index_key, binding, client_id, client_secret,
            execute=False, exchange=exchange_once):
    """Only fixed status strings leave this operation; no automatic retries."""
    if (conn.autocommit is not False
            or getattr(conn.info.transaction_status, 'name', None) != 'IDLE'):
        return 'BLOCKED: fresh_transaction_required'
    requested = issued = committing = False
    known_rejection = None
    try:
        from nexus_adaptacao.google_oauth_pg_storage import _digest, _json
        from nexus_adaptacao.google_oauth_official_exchange import _CLIENT_SECRET
        from nexus_adaptacao.google_oauth_readonly_preflight import _CLIENT
        admin.require(type(execute) is bool and type(binding) is dict and set(binding) == set(admin.KEYS))
        admin.require(type(index_key) is bytes and len(index_key) == 32)
        admin.require(all(type(binding[k]) is str and 1 <= len(binding[k]) <= 512
                          and all(ord(c) >= 33 and ord(c) != 127 for c in binding[k])
                          for k in admin.KEYS))
        admin.require(type(client_id) is str and _CLIENT.fullmatch(client_id)
                      and type(client_secret) is str and _CLIENT_SECRET.fullmatch(client_secret))
        policy_locator = _digest(index_key, 'calendar-read-policy-binding',
                                 [binding[k] for k in admin.KEYS])
        locator = _digest(index_key, 'binding',
                          [binding[k] for k in ('clinic_id', 'calendar_id', 'google_account')])
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED, '
                        + ('READ WRITE' if execute else 'READ ONLY'))
            custody(cur)
            cur.execute(admin.SELECT, (policy_locator,))
            before_policy = cur.fetchone()
            admin.validate(before_policy, cipher, policy_locator, binding)
            admin.require(before_policy[2] is True)
            if execute:
                cur.execute(FENCE_LOCK)
                cur.execute('LOCK TABLE nexus_oauth_v1.enrollment_locks IN SHARE MODE')
            fence_clear(cur, locator)
            cur.execute(TOKEN_SELECT + (' FOR UPDATE OF t' if execute else ''), (locator,))
            before = cur.fetchone()
            data, expiry = token_data(before, cipher, locator, binding)
            now = before_policy[10]
            if expiry > now + timedelta(minutes=2):
                conn.rollback()
                return 'ALREADY_VALID_NO_CHANGE'
            if not execute:
                conn.rollback()
                return 'INSPECTED_EXPIRED_REFRESH_READY'
            requested = True
            try:
                result = exchange(client_id=client_id, client_secret=client_secret,
                                  refresh_token=data['refresh_token'])
            except ProviderRejected as exc:
                known_rejection = ('BLOCKED: google_reauthorization_required' if exc.reauth
                                   else 'BLOCKED: provider_rejected_refresh')
                raise
            issued = True
            admin.require(type(result) is dict and result.get('token_type') == 'Bearer')
            admin.require(token_string(result.get('access_token')))
            seconds = result.get('expires_in')
            admin.require(type(seconds) is int and 300 <= seconds <= 86400)
            scope = result.get('scope')
            admin.require(type(scope) is str and len(scope.split()) == len(SCOPES)
                          and set(scope.split()) == set(SCOPES))
            new_refresh = result.get('refresh_token', data['refresh_token'])
            admin.require(token_string(new_refresh))
            refreshed = dict(data, access_token=result['access_token'], refresh_token=new_refresh,
                             expires_at=(now + timedelta(seconds=seconds)).isoformat())
            # Revalidate and briefly lock current policy only after the network call.
            cur.execute(admin.SELECT + ' FOR SHARE', (policy_locator,))
            after_policy = cur.fetchone()
            admin.validate(after_policy, cipher, policy_locator, binding)
            admin.require(after_policy[:10] == before_policy[:10]
                          and after_policy[10] >= now
                          and now + timedelta(seconds=seconds) > after_policy[10] + timedelta(minutes=2))
            envelope = cipher.seal('tokens', locator, _json(refreshed))
            cur.execute(TOKEN_UPDATE, (*envelope, locator, *before))
            after = cur.fetchone()
            admin.require(after is not None and cur.fetchone() is None
                          and tuple(after[:3]) == tuple(envelope) and after[3] == before[3])
            actual, actual_expiry = token_data(after, cipher, locator, binding)
            admin.require(actual == refreshed and actual_expiry > after_policy[10] + timedelta(minutes=2))
            cur.execute(TOKEN_SELECT, (locator,))
            persisted = cur.fetchone()
            admin.require(persisted == after)
            custody(cur)
            fence_clear(cur, locator)
        committing = True
        conn.commit()
        return 'COMMITTED_REFRESHED_EXISTING_READ'
    except Exception:
        if committing:
            return 'COMMIT_UNCERTAIN_DO_NOT_RETRY'
        try:
            conn.rollback()
        except Exception:
            return 'ROLLBACK_UNCERTAIN_DO_NOT_RETRY'
        if known_rejection:
            return known_rejection
        if issued:
            return 'REFRESH_ISSUED_NOT_COMMITTED_DO_NOT_RETRY'
        if requested:
            return 'PROVIDER_OUTCOME_UNCERTAIN_DO_NOT_RETRY'
        return 'BLOCKED: refresh_precheck_rejected'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh-approved-existing-read', action='store_true')
    args = parser.parse_args()
    conn = None
    password = None
    kwargs = {}
    try:
        import psycopg
        admin.require(os.environ.get('RENDER_GIT_COMMIT') == admin.LIVE)
        admin.require(os.environ.get('NEXUS_OPERATOR_PILOT_REFRESH_ENABLED') in (None, '', '0'))
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nexus_integrado'))
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_oauth_pg_storage import _unique_object
        rows = json.loads(os.environ['NEXUS_GOOGLE_BINDINGS_JSON'], object_pairs_hook=_unique_object)
        admin.require(type(rows) is list and len(rows) == 1 and type(rows[0]) is list and len(rows[0]) == 4)
        dsn = 'postgresql://' + admin.SHELL_LOGIN + '@' + admin.HOST + '/' + admin.DB
        deps = build_storage_dependencies(os.environ, dsn=dsn)
        password = admin.shell_password()
        kwargs['password'] = password
        conn = psycopg.connect(dsn, **kwargs, sslmode='require', connect_timeout=5, autocommit=False,
            options='-c search_path=pg_catalog,public -c statement_timeout=5000 '
                    '-c lock_timeout=2000 -c idle_in_transaction_session_timeout=30000 '
                    '-c default_transaction_read_only=on')
        status = refresh(conn, cipher=deps.cipher, index_key=deps.index_key,
            binding=dict(zip(admin.KEYS, rows[0])), client_id=os.environ['NEXUS_GOOGLE_CLIENT_ID'],
            client_secret=os.environ['NEXUS_GOOGLE_CLIENT_SECRET'],
            execute=args.refresh_approved_existing_read)
    except Exception:
        status = 'BLOCKED: private_refresh_context_unavailable'
    finally:
        signal.alarm(0)
        password = None
        kwargs.clear()
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    print(status)
    return 0 if status.startswith(('INSPECTED_', 'ALREADY_', 'COMMITTED_')) else 1


if __name__ == '__main__':
    raise SystemExit(main())
