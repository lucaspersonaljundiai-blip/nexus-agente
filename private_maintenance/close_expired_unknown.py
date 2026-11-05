"""Private one-time retirement of an expired UNKNOWN refresh run.

Inspection is read-only. Explicit execution creates one owner-only append-only
receipt table and changes only fence.state, in the same transaction. It neither
resolves the old provider outcome nor grants operational readiness. No provider
call, token mutation, successor, START, permission grant or automatic retry.
External evidence is supplied by the trusted operator of this private process;
JSON is a record of that observation, not a substitute for authentication.
"""
import argparse
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import signal
import sys

import activate_continuous_read as admin
import refresh_google_read as read_refresh

SCHEMA = 'nexus_private_close_v1'
TABLE = SCHEMA + '.receipts'
WEB = 'srv-dbcne4tg1s2s73dt5ph0'
WORKER = 'srv-dbj8rk942hec73cb5beg'
WORKSPACE = 'tea-dbc01g6q1p3s73bq1i3g'
OUTCOME = 'INDETERMINATE_NOT_REPLAYED'
FLAG_KEYS = ('NEXUS_OPERATOR_PILOT_REFRESH_ENABLED',
             'NEXUS_OPERATOR_PILOT_CANCEL_ENABLED',
             'NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED')
LOCKS = (
    'LOCK TABLE nexus_pilot_refresh_v1.fences IN SHARE ROW EXCLUSIVE MODE NOWAIT',
    'LOCK TABLE nexus_pilot_refresh_v1.operations, nexus_pilot_refresh_v1.private_approvals, '
    'nexus_oauth_v1.enrollment_locks, nexus_oauth_v1.tokens, '
    'nexus_google_write_oauth_v1.credential_locks, nexus_google_write_oauth_v1.credentials, '
    'nexus_google_write_policy_v1.policies, nexus_calendar_policy_v1.policies, '
    'nexus_operator_v1.principals, public.nexus_family_pilot_window, '
    'public.nexus_family_pilot_window_history, public.trinity_test_booking_claim, '
    'public.nexus_family_calendar_writes, morpheus_changes_v1.operations, '
    'morpheus_changes_v1.bookings IN SHARE MODE NOWAIT',
)
PENDING_CHECK = """SELECT
 NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s),
 NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s),
 NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s),
 NOT EXISTS(SELECT 1 FROM public.trinity_test_booking_claim WHERE clinic_id=%s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected'))),
 NOT EXISTS(SELECT 1 FROM public.nexus_family_calendar_writes WHERE clinic_id=%s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected'))),
 NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.operations WHERE clinic=%s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected'))),
 NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.bookings WHERE clinic=%s AND pending IS NOT NULL)
"""
# No IF NOT EXISTS: an existing object or ambiguous prior execution is a hard
# stop. No existing schema, table, grant or default privilege is altered.
DDL = (
    'CREATE SCHEMA nexus_private_close_v1',
    'REVOKE ALL ON SCHEMA nexus_private_close_v1 FROM PUBLIC, nexus_pilot_runtime_v1',
    """CREATE TABLE nexus_private_close_v1.receipts (
      receipt_id text PRIMARY KEY CHECK(receipt_id ~ '^[0-9a-f]{64}$'),
      recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      group_id bytea NOT NULL CHECK(octet_length(group_id)=32),
      run_id text NOT NULL, generation bigint NOT NULL CHECK(generation>0),
      purpose text NOT NULL CHECK(purpose='CLOSE_EXPIRED_UNKNOWN_ONLY'),
      historical_outcome text NOT NULL CHECK(historical_outcome='INDETERMINATE_NOT_REPLAYED'),
      operational boolean NOT NULL CHECK(operational=FALSE),
      current_instruction jsonb NOT NULL CHECK(jsonb_typeof(current_instruction)='object'),
      external_observation jsonb NOT NULL CHECK(jsonb_typeof(external_observation)='object'),
      implementation_sha256 text NOT NULL CHECK(implementation_sha256 ~ '^[0-9a-f]{64}$'),
      before_snapshot jsonb NOT NULL CHECK(jsonb_typeof(before_snapshot)='object'),
      after_snapshot jsonb NOT NULL CHECK(jsonb_typeof(after_snapshot)='object'),
      before_sha256 text NOT NULL CHECK(before_sha256 ~ '^[0-9a-f]{64}$'),
      after_sha256 text NOT NULL CHECK(after_sha256 ~ '^[0-9a-f]{64}$'),
      UNIQUE(group_id,run_id,generation),
      CHECK(before_snapshot->'fence'->>'state'='UNKNOWN'),
      CHECK(after_snapshot->'fence'->>'state'='CLOSED'),
      CHECK((before_snapshot #- '{fence,state}')=(after_snapshot #- '{fence,state}'))
    )""",
    'REVOKE ALL ON TABLE nexus_private_close_v1.receipts FROM PUBLIC, nexus_pilot_runtime_v1',
    """CREATE FUNCTION nexus_private_close_v1.reject_rewrite() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      BEGIN RAISE EXCEPTION 'private_close_receipt_append_only'; END; $$""",
    'REVOKE ALL ON FUNCTION nexus_private_close_v1.reject_rewrite() FROM PUBLIC, nexus_pilot_runtime_v1',
    'CREATE TRIGGER receipts_no_rewrite BEFORE UPDATE OR DELETE ON nexus_private_close_v1.receipts '
    'FOR EACH ROW EXECUTE FUNCTION nexus_private_close_v1.reject_rewrite()',
    'CREATE TRIGGER receipts_no_truncate BEFORE TRUNCATE ON nexus_private_close_v1.receipts '
    'FOR EACH STATEMENT EXECUTE FUNCTION nexus_private_close_v1.reject_rewrite()',
)
AUDIT_CUSTODY = """SELECT
 n.nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),
 c.relowner=n.nspowner, p.proowner=n.nspowner,
 NOT EXISTS(SELECT 1 FROM aclexplode(COALESCE(n.nspacl,acldefault('n',n.nspowner))) a
            WHERE a.grantee<>n.nspowner),
 NOT EXISTS(SELECT 1 FROM aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a
            WHERE a.grantee<>c.relowner),
 NOT EXISTS(SELECT 1 FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
            WHERE a.grantee<>p.proowner),
 NOT has_schema_privilege(%s,n.oid,'USAGE,CREATE'),
 NOT has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 NOT has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'),
 (SELECT count(*) FROM pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal
   AND t.tgenabled='O' AND t.tgfoid=p.oid)=2
 FROM pg_namespace n JOIN pg_class c ON c.relnamespace=n.oid
 JOIN pg_proc p ON p.pronamespace=n.oid
 WHERE n.nspname='nexus_private_close_v1' AND c.relname='receipts'
 AND p.proname='reject_rewrite' AND p.pronargs=0
"""
CAS = """UPDATE nexus_pilot_refresh_v1.fences f SET state='CLOSED'
 WHERE f.group_id=%s AND f.state='UNKNOWN' AND to_jsonb(f)=%s::jsonb
 AND f.authority_until<=clock_timestamp() AND f.maintenance_until<=clock_timestamp()
 AND (f.refresh_ready_until IS NULL OR f.refresh_ready_until<=clock_timestamp())
 RETURNING to_jsonb(f)"""
INSERT = """INSERT INTO nexus_private_close_v1.receipts
 (receipt_id,group_id,run_id,generation,purpose,historical_outcome,operational,
 current_instruction,external_observation,implementation_sha256,before_snapshot,after_snapshot,
 before_sha256,after_sha256)
 VALUES(%s,%s,%s,%s,'CLOSE_EXPIRED_UNKNOWN_ONLY','INDETERMINATE_NOT_REPLAYED',FALSE,
 %s::jsonb,%s::jsonb,%s,%s::jsonb,%s::jsonb,%s,%s) RETURNING receipt_id"""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def nonce(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def moment(value):
    admin.require(type(value) is str)
    result = datetime.fromisoformat(value)
    admin.require(result.tzinfo is not None and result.utcoffset() is not None)
    return result


def bytea(value):
    admin.require(type(value) is str and value.startswith('\\x'))
    return bytes.fromhex(value[2:])


def envelope(row):
    return row['key_id'], bytea(row['nonce']), bytea(row['ciphertext'])


def validate_observation(observation, *, now, env):
    required = {'source','observed_at','web_service_id','worker_service_id','workspace_id',
                'worker_status','web_commit','web_refresh_enabled','web_cancel_enabled',
                'web_reschedule_enabled','web_supervisor_enabled','evidence_sha256'}
    admin.require(type(observation) is dict and set(observation) == required)
    admin.require(observation['source'] == 'authenticated_render_control_plane'
                  and observation['web_service_id'] == WEB
                  and observation['worker_service_id'] == WORKER
                  and observation['workspace_id'] == WORKSPACE
                  and observation['worker_status'] == 'suspended'
                  and observation['web_commit'] == admin.LIVE
                  and nonce(observation['evidence_sha256']))
    observed = moment(observation['observed_at'])
    admin.require(observed <= now < observed + timedelta(seconds=60))
    admin.require(all(observation[k] is False for k in
                      ('web_refresh_enabled','web_cancel_enabled','web_reschedule_enabled')))
    admin.require(type(observation['web_supervisor_enabled']) is bool)
    admin.require(env.get('RENDER_GIT_COMMIT') == admin.LIVE
                  and env.get('RENDER_SERVICE_ID') == WEB
                  and all(env.get(k) in (None, '', '0') for k in FLAG_KEYS)
                  and env.get('NEXUS_OPERATOR_SUPERVISOR_ENABLED') in (None, '', '0', '1')
                  and (env.get('NEXUS_OPERATOR_SUPERVISOR_ENABLED') == '1')
                      == observation['web_supervisor_enabled'])


def locators(binding, index_key, payload):
    from nexus_adaptacao.google_oauth_pg_storage import _digest, _json
    return {
        'read': _digest(index_key, 'binding', [binding[k] for k in
                                            ('clinic_id','calendar_id','google_account')]),
        'read_policy': _digest(index_key, 'calendar-read-policy-binding', [binding[k] for k in admin.KEYS]),
        'write': _digest(index_key, 'write-credential-binding-v1', [binding[k] for k in admin.KEYS]),
        'write_policy': _digest(index_key, 'google-write-policy-binding-v1',
                               [payload[k] for k in (*admin.KEYS,'professional_id','unit_id')]),
        'principal': hmac.digest(index_key, _json(['nexus-operator-index-v1', 'subject',
                   ['https://accounts.google.com', binding['google_account']]]), 'sha256'),
    }


def validate_snapshot(snapshot, *, binding, index_key, cipher, now, client_id):
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
    admin.require(type(snapshot) is dict and set(snapshot) == {
        'fence','approval','window','history','read_policy','write_policy',
        'read_token','write_credential','principal'})
    rp = snapshot['read_policy']
    from nexus_adaptacao.google_oauth_pg_storage import _digest
    rh = _digest(index_key, 'calendar-read-policy-binding', [binding[k] for k in admin.KEYS])
    admin.require(rp['valid_until'] == 'infinity' and bytea(rp['binding_hash']) == rh)
    admin.validate((rp['revision'],None,True,rp['read_authorized'],rp['clinic_consented'],
                    rp['paused'],rp['revoked'],*envelope(rp),now), cipher,rh,binding)
    payload = json.loads(cipher.open('calendar-read-policy',rh,envelope(rp)),object_pairs_hook=_unique_object)
    ids = locators(binding,index_key,payload)
    f,a,w,p = (snapshot[k] for k in ('fence','approval','window','write_policy'))
    admin.require(f['state'] == 'UNKNOWN' and f['lock_anchor'] is True
                  and bytea(f['group_id']) == ids['read'] and f['clinic_id'] == binding['clinic_id']
                  and type(f['run_id']) is str and 1 <= len(f['run_id']) <= 256
                  and type(f['generation']) is int and f['generation'] > 0
                  and nonce(f['owner_nonce']) and nonce(f['custodian_nonce'])
                  and type(f['read_refresh_authorized']) is bool and type(f['write_refresh_authorized']) is bool)
    admin.require(all(moment(f[k]) <= now for k in ('maintenance_until','authority_until'))
                  and (f['refresh_ready_until'] is None or moment(f['refresh_ready_until']) <= now))
    admin.require(bytea(a['group_id']) == ids['read'] and a['run_id'] == f['run_id']
                  and a['custodian_nonce'] == f['custodian_nonce']
                  and bytea(a['read_binding_hash']) == ids['read']
                  and bytea(a['write_binding_hash']) == ids['write']
                  and bytea(a['policy_binding_hash']) == ids['write_policy']
                  and nonce(a['execution_claim_nonce']) and moment(a['execution_claimed_at']) <= now)
    admin.require(all(moment(a[k]) <= now for k in
                      ('approved_until','run_closes_at','authority_valid_until')))
    admin.require(w['clinic_id'] == binding['clinic_id'] and w['active_run_id'] == f['run_id']
                  and moment(w['closes_at']) <= now and type(snapshot['history']) is list)
    matches = [h for h in snapshot['history'] if h['clinic_id'] == binding['clinic_id'] and h['run_id'] == f['run_id']]
    admin.require(len(matches) == 1 and moment(matches[0]['closes_at']) <= now)
    admin.require(bytea(p['binding_hash']) == ids['write_policy']
                  and p['create_authorized'] is False and moment(p['valid_until']) <= now)
    wp = json.loads(cipher.open('google-write-policy-v1',ids['write_policy'],envelope(p)),object_pairs_hook=_unique_object)
    fields = {k:payload[k] for k in (*admin.KEYS,'professional_id','unit_id')}
    admin.require(type(wp) is dict and set(wp) == set(fields)|{'policy_ref','consent_ref','credential_ref'}
                  and all(wp[k] == v for k,v in fields.items())
                  and wp['policy_ref'] == a['policy_ref'] and wp['consent_ref'] == a['consent_ref'])
    wr = snapshot['write_credential']
    admin.require(bytea(wr['binding_hash']) == ids['write'])
    vault = PostgresWriteCredentialVault(lambda: None,cipher,index_key=index_key,clock=lambda: now)
    secret,ref,_ = vault._decode_fields(binding,(bytea(wr['credential_ref']),bytea(wr['enrollment_hash']),*envelope(wr)))
    admin.require(secret.get('oauth_client_id') == client_id and ref.hex() == wp['credential_ref'])
    del secret
    rr = snapshot['read_token']
    admin.require(bytea(rr['binding_hash']) == ids['read'])
    secret,_ = read_refresh.token_data((*envelope(rr),moment(rr['created_at'])),cipher,ids['read'],binding)
    del secret  # Access expiry is irrelevant to retiring the historical run.
    principal = snapshot['principal']
    admin.require(bytea(principal['subject_hash']) == ids['principal'] and principal['active'] is True)
    identity = json.loads(cipher.open('operator-principal',ids['principal'],envelope(principal)),object_pairs_hook=_unique_object)
    admin.require(identity == {'issuer':'https://accounts.google.com','subject':binding['google_account'],
        'operator_id':binding['operator_id'],'clinic_id':binding['clinic_id'],
        'calendar_id':binding['calendar_id'],'google_link_authorized':True})


def one_json(cur, table, where, params):
    # Table/where are exclusively fixed strings below, never external inputs.
    cur.execute('SELECT to_jsonb(t) FROM '+table+' t WHERE '+where,params)
    row = cur.fetchone()
    admin.require(row is not None and len(row) == 1 and type(row[0]) is dict and cur.fetchone() is None)
    return row[0]


def read_snapshot(cur, *, binding, index_key, cipher):
    from nexus_adaptacao.google_oauth_pg_storage import _digest,_unique_object
    rh = _digest(index_key,'calendar-read-policy-binding',[binding[k] for k in admin.KEYS])
    rp = one_json(cur,admin.TABLE,'binding_hash=%s',(rh,))
    payload = json.loads(cipher.open('calendar-read-policy',rh,envelope(rp)),object_pairs_hook=_unique_object)
    ids = locators(binding,index_key,payload)
    f = one_json(cur,'nexus_pilot_refresh_v1.fences','group_id=%s',(ids['read'],))
    a = one_json(cur,'nexus_pilot_refresh_v1.private_approvals',
                 'group_id=%s AND run_id=%s AND custodian_nonce=%s',(ids['read'],f['run_id'],f['custodian_nonce']))
    result = {'fence':f,'approval':a,'read_policy':rp}
    for key,table,column,value in (
        ('window','public.nexus_family_pilot_window','clinic_id',binding['clinic_id']),
        ('write_policy','nexus_google_write_policy_v1.policies','binding_hash',ids['write_policy']),
        ('read_token','nexus_oauth_v1.tokens','binding_hash',ids['read']),
        ('write_credential','nexus_google_write_oauth_v1.credentials','binding_hash',ids['write']),
        ('principal','nexus_operator_v1.principals','subject_hash',ids['principal'])):
        result[key] = one_json(cur,table,column+'=%s',(value,))
    cur.execute('SELECT to_jsonb(t) FROM public.nexus_family_pilot_window_history t '
                'WHERE clinic_id=%s ORDER BY run_id',(binding['clinic_id'],))
    result['history'] = [row[0] for row in cur.fetchall()]
    cur.execute(PENDING_CHECK,(ids['read'],ids['read'],ids['write'],*([binding['clinic_id']]*4)))
    admin.require(cur.fetchone() == (True,)*7)
    cur.execute('SELECT clock_timestamp()')
    return result,cur.fetchone()[0]


def close_unknown(conn, *, cipher,index_key,binding,env,observation,authorization,
                  implementation_sha256,reconciliation_id,execute=False):
    if (conn.autocommit is not False or getattr(conn.info.transaction_status,'name',None) != 'IDLE'):
        return 'BLOCKED: fresh_transaction_required'
    committing = False
    stage = 'context'
    try:
        admin.require(type(execute) is bool and type(index_key) is bytes and len(index_key) == 32
                      and type(binding) is dict and set(binding) == set(admin.KEYS))
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED, '+('READ WRITE' if execute else 'READ ONLY'))
            stage = 'custody'
            admin.custody(cur,render_shell=True)
            if execute:
                stage = 'locks'
                for sql in LOCKS:cur.execute(sql)
            stage = 'snapshot_read'
            before,now = read_snapshot(cur,binding=binding,index_key=index_key,cipher=cipher)
            stage = 'snapshot_validation'
            validate_snapshot(before,binding=binding,index_key=index_key,cipher=cipher,now=now,
                              client_id=env['NEXUS_GOOGLE_CLIENT_ID'])
            if not execute:
                conn.rollback()
                return 'INSPECTED_EXPIRED_UNKNOWN_NO_CHANGE'
            stage = 'external_observation'
            validate_observation(observation,now=now,env=env)
            stage = 'current_instruction'
            admin.require(nonce(reconciliation_id) and nonce(implementation_sha256)
                          and reconciliation_id not in (before['fence']['owner_nonce'],
                            before['fence']['custodian_nonce'],before['approval']['execution_claim_nonce']))
            admin.require(type(authorization) is dict and set(authorization) ==
                          {'action','source','approved_by','instruction'}
                          and authorization['action'] == 'CLOSE_EXPIRED_UNKNOWN_ONLY'
                          and authorization['source'] == 'current_user_instruction'
                          and authorization['approved_by'] == 'Lucas'
                          and type(authorization['instruction']) is str
                          and 1 <= len(authorization['instruction']) <= 4096)
            # This is a NEW current administrative decision, not reconstruction
            # of a missing historical approval or a refresh/successor grant.
            stage = 'audit_provision'
            cur.execute('SELECT to_regnamespace(%s)',(SCHEMA,))
            admin.require(cur.fetchone() == (None,))
            for sql in DDL:cur.execute(sql)
            stage = 'audit_acl'
            cur.execute(AUDIT_CUSTODY,(admin.RUNTIME,)*3)
            admin.require(cur.fetchone() == (True,)*10 and cur.fetchone() is None)
            cur.execute('SELECT clock_timestamp()')
            stage = 'external_observation'
            validate_observation(observation,now=cur.fetchone()[0],env=env)
            f = before['fence']
            group = bytea(f['group_id'])
            stage = 'fence_cas'
            cur.execute(CAS,(group,canonical(f)))
            changed = cur.fetchone()
            expected = dict(f,state='CLOSED')
            admin.require(changed == (expected,) and cur.fetchone() is None)
            stage = 'preserved_readback'
            after,_ = read_snapshot(cur,binding=binding,index_key=index_key,cipher=cipher)
            admin.require(after == dict(before,fence=expected))
            stage = 'audit_write'
            cur.execute(INSERT,(reconciliation_id,group,f['run_id'],f['generation'],
                canonical(authorization),canonical(observation),implementation_sha256,
                canonical(before),canonical(after),digest(before),digest(after)))
            admin.require(cur.fetchone() == (reconciliation_id,) and cur.fetchone() is None)
            cur.execute('SELECT before_snapshot,after_snapshot,historical_outcome,operational FROM '+TABLE+
                        ' WHERE receipt_id=%s',(reconciliation_id,))
            admin.require(cur.fetchone() == (before,after,OUTCOME,False) and cur.fetchone() is None)
            stage = 'final_custody'
            admin.custody(cur,render_shell=True)
        committing = True
        conn.commit()
        return 'COMMITTED_CLOSE_ONLY_READBACK_REQUIRED'
    except Exception:
        if committing:return 'COMMIT_UNCERTAIN_DO_NOT_RETRY'
        try:conn.rollback()
        except Exception:return 'ROLLBACK_UNCERTAIN_DO_NOT_RETRY'
        return 'BLOCKED: close_'+stage+'_rejected_no_commit'


def verify_close(conn, *, cipher,index_key,binding,env,reconciliation_id):
    """Independent fresh read-only connection; run before any later token repair."""
    if (conn.autocommit is not False or getattr(conn.info.transaction_status,'name',None) != 'IDLE'):
        return 'BLOCKED: fresh_transaction_required'
    try:
        admin.require(nonce(reconciliation_id))
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ ONLY')
            admin.custody(cur,render_shell=True)
            cur.execute(AUDIT_CUSTODY,(admin.RUNTIME,)*3)
            admin.require(cur.fetchone() == (True,)*10 and cur.fetchone() is None)
            cur.execute('SELECT before_snapshot,after_snapshot,before_sha256,after_sha256,'
                        'historical_outcome,operational,purpose FROM '+TABLE+' WHERE receipt_id=%s',
                        (reconciliation_id,))
            row = cur.fetchone()
            admin.require(row is not None and len(row) == 7 and cur.fetchone() is None)
            before,after,bh,ah,outcome,operational,purpose = row
            admin.require(outcome == OUTCOME and operational is False
                          and purpose == 'CLOSE_EXPIRED_UNKNOWN_ONLY'
                          and digest(before) == bh and digest(after) == ah
                          and before['fence']['state'] == 'UNKNOWN'
                          and after == dict(before,fence=dict(before['fence'],state='CLOSED')))
            actual,now = read_snapshot(cur,binding=binding,index_key=index_key,cipher=cipher)
            admin.require(actual == after)
            validate_snapshot(before,binding=binding,index_key=index_key,cipher=cipher,now=now,
                              client_id=env['NEXUS_GOOGLE_CLIENT_ID'])
        conn.rollback()
        return 'VERIFIED_CLOSE_ONLY_NOT_OPERATIONAL'
    except Exception:
        try:conn.rollback()
        except Exception:return 'READBACK_UNCERTAIN_DO_NOT_RETRY'
        return 'BLOCKED: independent_close_readback_rejected'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-approved-close-only',action='store_true')
    parser.add_argument('--verify-only',action='store_true')
    parser.add_argument('--observation-json')
    parser.add_argument('--authorization-json')
    parser.add_argument('--implementation-sha256')
    parser.add_argument('--reconciliation-id')
    args = parser.parse_args()
    conn = None
    password = None
    kwargs = {}
    try:
        import psycopg
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_oauth_pg_storage import _unique_object
        admin.require(os.environ.get('RENDER_GIT_COMMIT') == admin.LIVE)
        admin.require(not (args.execute_approved_close_only and args.verify_only))
        rows = json.loads(os.environ['NEXUS_GOOGLE_BINDINGS_JSON'],object_pairs_hook=_unique_object)
        admin.require(type(rows) is list and len(rows) == 1 and type(rows[0]) is list and len(rows[0]) == 4)
        dsn = 'postgresql://'+admin.SHELL_LOGIN+'@'+admin.HOST+'/'+admin.DB
        deps = build_storage_dependencies(os.environ,dsn=dsn)
        password = admin.shell_password()
        kwargs['password'] = password
        conn = psycopg.connect(dsn,**kwargs,sslmode='require',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog,public -c statement_timeout=5000 '
                    '-c lock_timeout=2000 -c idle_in_transaction_session_timeout=15000 '
                    '-c default_transaction_read_only=on')
        common = dict(cipher=deps.cipher,index_key=deps.index_key,
                      binding=dict(zip(admin.KEYS,rows[0])),env=os.environ,
                      reconciliation_id=args.reconciliation_id)
        if args.verify_only:
            status = verify_close(conn,**common)
        else:
            status = close_unknown(conn,**common,
                observation=json.loads(args.observation_json,object_pairs_hook=_unique_object) if args.observation_json else None,
                authorization=json.loads(args.authorization_json,object_pairs_hook=_unique_object) if args.authorization_json else None,
                implementation_sha256=args.implementation_sha256,execute=args.execute_approved_close_only)
    except Exception:
        status = 'BLOCKED: private_close_context_unavailable'
    finally:
        signal.alarm(0)
        password = None
        kwargs.clear()
        if conn is not None:
            try:conn.close()
            except Exception:pass
    print(status)
    return 0 if status.startswith(('INSPECTED_','COMMITTED_','VERIFIED_')) else 1


if __name__ == '__main__':raise SystemExit(main())
