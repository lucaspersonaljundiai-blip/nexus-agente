"""Existing operator channel + real PostgreSQL + signed receipt; Meta HTTP fake.
This is a separate component acceptance, NOT automatic booking notification.
Uses only an exclusive disposable database; never enables the local server.
"""
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from unittest.mock import patch
import psycopg
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'nexus_integrado'))
from ephemeral_local import ephemeral_database, maintenance, exclusive_name, checked_dsn
from nexus_adaptacao import operator_whatsapp_send as sender
from nexus_adaptacao.meta_webhook_application import application


def check_receipt_batches(dsn, database, config, provider, request_batch):
    """Exercise the actual signed receiver using only the exclusive fixture."""
    from nexus_adaptacao import family_pilot_receipts as family
    exclusive_name(database)
    checked_dsn(dsn, database)
    clinic, phone, recipient = config['clinic'], config['phone'], config['recipient']
    recipient_digest = sender._digest(config, 'operator-recipient', clinic, recipient)

    def receipt(identity, state):
        return {'id': identity, 'status': state, 'recipient_id': recipient, 'timestamp': '1700000000'}

    def count(table):
        if table not in ('nexus_operator_whatsapp_receipts', 'nexus_family_reply_receipts'):
            raise ValueError('Unexpected fixture table')
        with psycopg.connect(dsn) as conn:
            return conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]

    initial = count('nexus_operator_whatsapp_receipts')
    assert initial == 1  # Delivered in the existing single-receipt scenario.
    family_id = 'wamid.synthetic.family.batch'
    family_event = hashlib.sha256(b'fictional-patient-event').hexdigest()
    contact = hashlib.sha256(b'fictional-patient-contact').hexdigest()
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO nexus_family_pilot_events
            (clinic_id,event_digest,sender_digest,reply_text,delivery_state)
            VALUES (%s,%s,%s,%s,'accepted')""", (clinic, family_event, contact, 'fixture'))
        family.bind_accepted_reply(cur, clinic_id=clinic, phone_id=phone, sender_digest=contact,
                                   provider_id=family_id, event_digest=family_event, digest_key=config['key'])
    with patch.dict(os.environ, {'NEXUS_META_SANDBOX_ACK': '1', 'NEXUS_META_ALLOWED_TEST_SENDER': recipient}):
        for unowned_id in ('wamid.synthetic.unbound.batch', family_id):
            status, body = request_batch([receipt(provider, 'read'), receipt(unowned_id, 'read')])
            assert (status, body) == ('503 Service Unavailable', b'receipt_batch_unavailable')
            assert count('nexus_operator_whatsapp_receipts') == initial
            assert count('nexus_family_reply_receipts') == 0
        # The preceding uncertainty fixture has a durable unbound operator
        # attempt. Even an all-unrecognized batch may belong to that attempt.
        unknown = [receipt('wamid.synthetic.early.batch', 'read'), receipt('wamid.synthetic.early.batch','sent')]
        assert request_batch(unknown) == ('503 Service Unavailable', b'receipt_batch_unavailable')
        with patch.dict(os.environ, {'NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256':'invalid'}):
            assert request_batch([receipt(provider,'read'),receipt(provider,'sent')]) == (
                '503 Service Unavailable', b'receipt_batch_unavailable')

    # Reject one row of a real PostgreSQL statement. A simultaneously enabled
    # lab ACK must not conceal the uncommitted professional receipt.
    maintenance("""ALTER TABLE nexus_operator_whatsapp_receipts ADD CONSTRAINT
        fixture_reject_sent CHECK (provider_state <> 'sent') NOT VALID;""", database)
    with patch.dict(os.environ, {'NEXUS_META_SANDBOX_ACK': '1', 'NEXUS_META_ALLOWED_TEST_SENDER': recipient}):
        status, body = request_batch([receipt(provider, 'read'), receipt(provider, 'sent')])
        assert (status, body) == ('503 Service Unavailable', b'receipt_batch_unavailable')
        assert count('nexus_operator_whatsapp_receipts') == initial
    maintenance('ALTER TABLE nexus_operator_whatsapp_receipts DROP CONSTRAINT fixture_reject_sent;', database)

    repeated = [receipt(provider, 'read')] * 1000
    for _ in range(2):
        assert request_batch(repeated, expected_at_ack=initial+1)[0] == '200 OK'
    assert request_batch(repeated + repeated[:1])[0] == '400 Bad Request'
    assert count('nexus_operator_whatsapp_receipts') == initial+1

    # The upper-bound test seeds bindings directly, without any provider HTTP.
    ids = ['wamid.synthetic.batch.' + str(i) for i in range(1000)]
    seeds = [(clinic, 'synthetic-batch-' + str(i), recipient_digest, 'fictional-payload',
              sender._digest(config, 'operator-provider', clinic, phone, recipient_digest, identity))
             for i, identity in enumerate(ids)]
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.executemany("""INSERT INTO nexus_operator_whatsapp_attempts
            (clinic_id,request_id,recipient_digest,payload_digest,claimed_at,state,provider_digest)
            VALUES (%s,%s,%s,%s,1,'accepted',%s)""", seeds)
    rows = [receipt(identity, 'delivered') for identity in ids]
    barrier = Barrier(2)
    def deliver(batch):
        barrier.wait(timeout=10)
        return request_batch(batch, expected_at_ack=initial+1+len(rows), split_entries=True)
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(deliver, rows), pool.submit(deliver, list(reversed(rows)))]
        for future in futures:
            assert future.result(timeout=20)[0] == '200 OK'
    elapsed_ms = round((time.monotonic()-start)*1000)
    assert count('nexus_operator_whatsapp_receipts') == initial+1+len(rows)
    return {'known_and_unbound_zero_partial_rows':True, 'patient_bound_id_zero_professional_rows':True,
            'insert_failure_rolls_back_without_alternate_ack':True, 'replay_1000_duplicates_one_new_row':True,
            'signed_1001_rejected':True, 'opposite_order_concurrent_1000_distinct':True,
            'multi_entry_multi_change_same_line_all_persisted':True,
            'unbound_uncertain_attempt_blocks_technical_ack':True,
            'invalid_configuration_blocks_technical_ack':True,
            'separate_connection_observes_all_rows_at_every_batch_ack':True,
            'distinct_ids':len(rows), 'concurrent_max_batch_total_ms':elapsed_ms}


def run(dsn, database):
    exclusive_name(database)
    checked_dsn(dsn, database)
    # Apply the reviewed additive artifact to this exclusive database only.
    source = Path(__file__).with_name('operator_channel_structure.sql').read_text()
    guard = "current_database()<>'nexus_pilot_local'"
    assert source.count(guard) == 1
    source = source.replace(guard, "current_database()<>'" + database + "'")
    maintenance('BEGIN;\n' + source + '\nCOMMIT;', database)
    token = 'synthetic-operator-token-' + 'x' * 40
    secret = 'synthetic-receipt-signing-secret-' + 'x' * 40
    env = {'NEXUS_OPERATOR_WHATSAPP_ENABLED': '1',
           'NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO': '5511900000002',
           'NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256': hashlib.sha256(token.encode()).hexdigest(),
           'NEXUS_META_TEST_CLINIC_ID': 'nexus-piloto',
           'NEXUS_META_TEST_PHONE_NUMBER_ID': sender.TEST_PHONE_ID,
           'NEXUS_META_ACCESS_TOKEN': 'synthetic-never-real-' + 'x' * 40,
           'NEXUS_META_GRAPH_VERSION': 'v24.0', 'NEXUS_META_POSTGRES_DSN': dsn,
           'NEXUS_META_EVENT_DIGEST_KEY': 'synthetic-digest-key-' + 'x' * 40,
           'NEXUS_META_CLINIC_PHONE_IDS_JSON': json.dumps({'nexus-piloto': sender.TEST_PHONE_ID}),
           'NEXUS_META_PROBE_ENABLED': '1', 'NEXUS_META_APP_SECRET': secret}
    doc = {'request_id': 'synthetic-professional-001', 'to': env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO'],
           'text': 'Teste local fictício de aviso ao profissional.'}
    checks = {}; calls = []; fail = [False]; lock = Lock()
    def query(sql, args=()):
        with psycopg.connect(dsn) as c:
            return c.execute(sql, args).fetchall()
    assert query('SELECT current_database(),current_user,session_user,(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())') == [(database, 'nexus_pilot_runtime_v1', 'nexus_pilot_runtime_v1', True)]
    checks['authenticated_runtime_tls'] = True
    class Response:
        status = 200
        def __init__(self, provider): self.provider = provider
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, n): return json.dumps({'messages': [{'id': self.provider}]}).encode()
    class Transport:
        def open(self, request, timeout):
            assert request.full_url.startswith('https://graph.facebook.com/')
            # A second SQL connection must see the committed durable claim.
            assert query("SELECT count(*) FROM nexus_operator_whatsapp_attempts WHERE state='attempted'")[0][0] >= 1
            with lock:
                provider = 'wamid.synthetic.operator.' + str(len(calls))
                calls.append((json.loads(request.data), provider))
            if fail[0]: raise OSError('synthetic provider uncertainty')
            return Response(provider)
    def call(document, *, authorized=True):
        raw = json.dumps(document).encode(); out = {}
        request = {'PATH_INFO': sender.SEND_PATH, 'REQUEST_METHOD': 'POST', 'QUERY_STRING': '',
                   'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': io.BytesIO(raw)}
        if authorized: request['HTTP_AUTHORIZATION'] = 'Bearer ' + token
        body = b''.join(application(request, lambda status, headers: out.update(status=status)))
        return out['status'], json.loads(body)
    def request_batch(statuses, *, valid=True, expected_at_ack=None, split_entries=False):
        def change(rows):
            return {'field':'messages','value':{'messaging_product':'whatsapp',
                    'metadata':{'phone_number_id':sender.TEST_PHONE_ID},'statuses':rows}}
        entries = [{'changes':[change(statuses)]}]
        if split_entries:
            entries = [{'changes':[change(statuses[:250]), change(statuses[250:500])]},
                       {'changes':[change(statuses[500:])]}]
        raw = json.dumps({'object':'whatsapp_business_account','entry':entries}).encode()
        out = {}
        sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if valid else '0' * 64
        def ack(status, headers):
            out['status'] = status
            if status == '200 OK':
                count = query('SELECT count(*) FROM nexus_operator_whatsapp_receipts')[0][0]
                assert count >= 1 if expected_at_ack is None else count == expected_at_ack
        body = b''.join(application({'PATH_INFO': '/webhooks/whatsapp', 'REQUEST_METHOD': 'POST', 'QUERY_STRING': '',
            'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': io.BytesIO(raw),
            'HTTP_X_HUB_SIGNATURE_256': 'sha256=' + sig}, ack))
        return out['status'], body
    def receipt(provider, *, valid=True, state='delivered'):
        return request_batch([{'id': provider, 'recipient_id': doc['to'], 'status': state}], valid=valid)[0]
    with patch.dict(os.environ, env, clear=True), patch('urllib.request.build_opener', return_value=Transport()), patch('socket.create_connection', side_effect=AssertionError('External network forbidden')):
        assert call(doc, authorized=False)[0] == '401 Unauthorized'
        assert call(doc | {'to': '5511900000003'})[0] == '403 Forbidden'
        assert not calls and query('SELECT count(*) FROM nexus_operator_whatsapp_attempts') == [(0,)]
        checks['unauthorized_and_foreign_recipient_no_write_or_send'] = True
        status, result = call(doc)
        assert status == '200 OK' and result['provider_accepted'] and not result['delivery_confirmed']
        checks['accepted_is_not_delivered'] = True
        provider = calls[-1][1]
        assert receipt(provider, valid=False) == '403 Forbidden'
        assert query('SELECT count(*) FROM nexus_operator_whatsapp_receipts') == [(0,)]
        checks['invalid_signature_no_receipt'] = True
        assert receipt(provider) == '200 OK' and receipt(provider) == '200 OK'
        config = sender._config(env)
        assert sender.status(config, doc['request_id'])['delivery_confirmed']
        assert query('SELECT count(*) FROM nexus_operator_whatsapp_receipts') == [(1,)]
        checks['signed_delivery_correlated_durable_before_ack'] = True
        n = len(calls); assert call(doc)[1]['external_attempts_this_call'] == 0 and len(calls) == n
        assert call(doc | {'text': 'changed text'})[0] == '409 Conflict' and len(calls) == n
        checks['replay_and_payload_conflict_no_resend'] = True
        race = doc | {'request_id': 'synthetic-professional-race'}; barrier = Barrier(2)
        def concurrent():
            barrier.wait(timeout=10)
            return call(race)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(concurrent) for _ in range(2)]
            results = [f.result(timeout=15) for f in futures]
        assert all(x[0] == '200 OK' for x in results) and len(calls) == n + 1
        assert sorted(x[1]['external_attempts_this_call'] for x in results) == [0, 1]
        checks['concurrent_same_request_one_provider_attempt'] = True
        fail[0] = True
        unknown = doc | {'request_id': 'synthetic-professional-uncertain'}
        assert call(unknown)[1]['state'] == 'unknown'; n = len(calls)
        assert call(unknown)[1]['external_attempts_this_call'] == 0 and len(calls) == n
        checks['unknown_result_never_retried'] = True
        with patch.dict(os.environ, {'NEXUS_OPERATOR_WHATSAPP_ENABLED': '0'}):
            assert call(doc)[0] == '503 Service Unavailable'
        assert len(calls) == n
        checks['disabled_no_send'] = True
        n = len(calls)
        batches = check_receipt_batches(dsn, database, config, provider, request_batch)
        assert len(calls) == n
        checks['receipts_make_zero_provider_calls'] = True
    maintenance("INSERT INTO nexus_operator_whatsapp_attempts(clinic_id,request_id,recipient_digest,payload_digest,claimed_at,state) VALUES ('foreign-clinic','synthetic-foreign','x','x',1,'attempted');", database)
    assert query("SELECT count(*) FROM nexus_operator_whatsapp_attempts WHERE clinic_id='foreign-clinic'") == [(0,)]
    try:
        with psycopg.connect(dsn) as c:
            c.execute("INSERT INTO nexus_operator_whatsapp_attempts(clinic_id,request_id,recipient_digest,payload_digest,claimed_at,state) VALUES ('foreign-clinic','synthetic-denied','x','x',1,'attempted')")
    except psycopg.errors.InsufficientPrivilege:
        checks['foreign_clinic_read_hidden_write_denied'] = True
    else: raise AssertionError('Foreign clinic insert allowed')
    return {'checks': checks, 'signed_receipt_batches': batches, 'provider_http': 'SIMULATED', 'automatic_booking_notification': False,
            'professional_real_receipt': False, 'complete_integrated_journey': False}


def main():
    cfg = json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
    with ephemeral_database(cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']) as (dsn, database):
        result = run(dsn, database)
    assert maintenance("SELECT count(*) FROM pg_database WHERE datname='" + database + "';") == '0'
    print(json.dumps(result | {'exclusive_database_removed': True, 'persistent_database_written': False}, sort_keys=True))


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print(json.dumps({'pass': False, 'error_type': type(exc).__name__}))
        raise SystemExit(1) from None
