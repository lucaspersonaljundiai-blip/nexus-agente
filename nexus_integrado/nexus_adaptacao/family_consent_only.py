"""Bounded, default-OFF consent intake. No Calendar, outbox or transport.

Uses existing enrolled contacts and event/audit tables; never enrolls a contact,
creates a schema, or acknowledges a DB failure. No payload/identifier logging.
"""
import json
import re
from datetime import datetime, timezone, timedelta
from .integration_envelope import inspect_signed_webhook, _reject_duplicate_json_fields
from .family_pilot_pg import _parse, _digest
from .family_role_policy import PATIENT_ROLES, allowed_patient_roles

ENABLE = 'NEXUS_FAMILY_CONSENT_ONLY_ENABLED'
OPEN = 'NEXUS_FAMILY_CONSENT_ONLY_OPENS_AT'
CLOSE = 'NEXUS_FAMILY_CONSENT_ONLY_CLOSES_AT'
PATH = '/webhooks/whatsapp'
CLINIC = 'nexus-piloto'
PHONE = '1368227223044885'
WABA = '3490306064464716'
# Legacy role names are opaque patient slots, not verified family relationships.
# A slot is still eligible only when explicitly enabled by the runtime policy.
ROLES = PATIENT_ROLES
REQUIRED_BASE_ROLES = frozenset(('MAE', 'IRMA'))
OFF = ('NEXUS_OPERATOR_SUPERVISOR_ENABLED', 'NEXUS_OPERATOR_PILOT_REFRESH_ENABLED',
       'NEXUS_OPERATOR_PILOT_CANCEL_ENABLED', 'NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED')


def require(ok):
    if not ok:
        raise PermissionError('Consent intake unavailable')


def instant(value):
    require(type(value) is str)
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo is not None and result.utcoffset() == timedelta(0))
    return result


def configuration(env, now):
    require(env.get(ENABLE) == '1' and all(env.get(k) in (None, '', '0') for k in OFF))
    opened, closed = instant(env.get(OPEN)), instant(env.get(CLOSE))
    require(timedelta(0) < closed-opened <= timedelta(hours=24) and opened <= now < closed)
    profile=env.get('NEXUS_FAMILY_CONSENT_PROFILE','legacy-multi-v1')
    require(profile in ('legacy-multi-v1','solo-current-v1'))
    if profile=='solo-current-v1':require(set(allowed_patient_roles(env))=={'PAI'})
    else:require(REQUIRED_BASE_ROLES <= set(allowed_patient_roles(env)))
    require(env.get('NEXUS_META_TEST_PHONE_NUMBER_ID') == PHONE)
    routes = json.loads(env['NEXUS_META_CLINIC_PHONE_IDS_JSON'], object_pairs_hook=_reject_duplicate_json_fields)
    require(routes == {CLINIC: PHONE})
    key = env['NEXUS_META_EVENT_DIGEST_KEY'].encode()
    secret = env['NEXUS_META_APP_SECRET'].encode()
    require(len(key) >= 32 and len(secret) >= 32)
    return opened, closed, key, secret, routes


def parse(raw, signature, env, now):
    opened, closed, key, secret, routes = configuration(env, now)
    inspection = inspect_signed_webhook(raw, signature, app_secret=secret, clinic_phone_ids=routes)
    require(inspection['clinic_id'] == CLINIC and inspection['item_count'] == 1)
    payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
    require(len(payload['entry']) == 1 and payload['entry'][0].get('id') == WABA)
    entry = payload['entry'][0]
    require(len(entry['changes']) == 1)
    event = _parse(raw, phone_id=PHONE)
    is_status = event['kind'] == 'status'
    original = entry['changes'][0]['value']['statuses' if is_status else 'messages'][0]
    if original.get('type') == 'button' and 'payload' in original.get('button', {}):
        require(type(original['button']['payload']) is str and bool(original['button']['payload']))
    stamp = original.get('timestamp')
    require(type(stamp) is str and re.fullmatch(r'[0-9]{1,12}', stamp) is not None)
    timestamp = int(stamp)
    when = datetime.fromtimestamp(timestamp, timezone.utc)
    require(opened <= when < closed and when <= now)
    if is_status:
        return {'contact': _digest(key, 'family_contact', CLINIC, event['sender']),
                'event': _digest(key, 'family_pilot_event', CLINIC, 'status', event['provider_id'], event['status']),
                'action': 'STATUS', 'state': event['status'], 'provider_id': event['provider_id'],
                'timestamp': timestamp, 'opens': opened, 'closes': closed}
    # Only literal explicit text/button consent. No option/list/booking interpretation.
    action = event['body'] if event.get('input_kind') in ('text', 'button', 'button_reply') and event['body'] in ('ACEITO', 'PARAR') else 'UNSUPPORTED'
    return {'contact': _digest(key, 'family_contact', CLINIC, event['sender']),
            'event': _digest(key, 'family_pilot_event', CLINIC, 'message', event['provider_id'], ''),
            'action': action, 'timestamp': timestamp, 'opens': opened, 'closes': closed}


def persist(intent, env):
    """One locked transaction; acknowledged only after its COMMIT returns.

    Inert reply_payload retains only signed provider time/action for ordering,
    not text/phone. delivery_state=none prevents any sender consuming the row.
    Contacts serialize concurrent messages; equal-time PARAR dominates ACEITO.
    """
    from psycopg.conninfo import conninfo_to_dict
    from .google_service_scram_pg import connect_service
    dsn = env['NEXUS_META_POSTGRES_DSN']
    parts = conninfo_to_dict(dsn)
    solo=env.get('NEXUS_FAMILY_CONSENT_PROFILE')=='solo-current-v1'
    host,database=(('dpg-dbqggalbedkc73dhkn30-a','nexus_whatsapp_inbox_teste') if solo else ('dpg-dbcp0h7avr4c73ctspb0-a','nexus_whatsapp_test_inbox'))
    require(parts.get('user') == 'nexus_pilot_runtime_v1' and
            parts.get('dbname') == database and
            parts.get('host') == host and
            not parts.get('service') and not parts.get('hostaddr'))
    with connect_service(dsn, sslmode='require', connect_timeout=5,
                         options='-c statement_timeout=5000 -c lock_timeout=2000') as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT current_user='nexus_pilot_runtime_v1',session_user=current_user,
                current_database()=%s,
                COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false),
                NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=current_user AND
                  (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb))""",(database,))
            require(cur.fetchone() == (True,)*5)
            cur.execute('SELECT clock_timestamp()')
            db_now = cur.fetchone()[0]
            require(intent['opens'] <= db_now < intent['closes'] and
                    datetime.fromtimestamp(intent['timestamp'], timezone.utc) <= db_now)
            cur.execute('''SELECT role,consent_confirmed FROM public.nexus_family_pilot_contacts
                WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE''', (CLINIC, intent['contact']))
            participant = cur.fetchone()
            require(participant is not None and participant[0] in ROLES and participant[0] in allowed_patient_roles(env))
            role = participant[0]
            if solo:
                require(role=='PAI')
                cur.execute('SELECT count(*) FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s',(CLINIC,))
                require(cur.fetchone()==(1,))
            if intent['action'] == 'STATUS':
                persist_receipt(cur, intent, env, role)
                cur.execute('SELECT clock_timestamp()')
                require(intent['opens'] <= cur.fetchone()[0] < intent['closes'])
                return
            cur.execute('''SELECT sender_digest,reply_payload FROM public.nexus_family_pilot_events
                WHERE clinic_id=%s AND event_digest=%s''', (CLINIC, intent['event']))
            previous = cur.fetchone()
            if previous is not None:
                require(previous[0] == intent['contact'])
                metadata = previous[1]
                if isinstance(metadata, dict) and 'consent_only_v1' in metadata:
                    require(metadata['consent_only_v1'] == {'action': intent['action'], 'timestamp': intent['timestamp']})
                return
            cur.execute('''SELECT reply_payload FROM public.nexus_family_pilot_events
                WHERE clinic_id=%s AND sender_digest=%s AND reply_payload ? 'consent_only_v1' ''',
                (CLINIC, intent['contact']))
            history = [r[0]['consent_only_v1'] for r in cur.fetchall()]
            controls = [h for h in history if h['action'] in ('ACEITO','PARAR')]
            stale = any(h['timestamp'] > intent['timestamp'] or
                        (h['timestamp'] == intent['timestamp'] and h['action'] == 'PARAR' and intent['action'] == 'ACEITO')
                        for h in controls)
            action = intent['action']
            outcome = 'prompt'  # existing neutral audit category; no queued reply
            decision = 'unsupported'
            if action in ('ACEITO', 'PARAR'):
                if stale:
                    outcome = 'prompt'
                    decision = 'stale_control'
                else:
                    cur.execute('''UPDATE public.nexus_family_pilot_contacts SET consent_confirmed=%s
                        WHERE clinic_id=%s AND contact_digest=%s''', (action == 'ACEITO', CLINIC, intent['contact']))
                    require(cur.rowcount == 1)
                    outcome = 'consented' if action == 'ACEITO' else 'opted_out'
                    decision = outcome
            cur.execute('''INSERT INTO public.nexus_family_pilot_audit
                (clinic_id,event_digest,role,event_kind,outcome) VALUES (%s,%s,%s,%s,%s)''',
                (CLINIC, intent['event'], role, 'patient', outcome))
            cur.execute('''INSERT INTO public.nexus_family_pilot_events
                (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s)''', (CLINIC, intent['event'], intent['contact'], '',
                json.dumps({'consent_only_v1': {'action': action, 'timestamp': intent['timestamp']}, 'consent_only_decision': decision}), 'none'))
            cur.execute('SELECT clock_timestamp()')
            require(intent['opens'] <= cur.fetchone()[0] < intent['closes'])


def persist_receipt(cur, intent, env, role):
    """Existing ledger only, on caller's locked transaction; no send or consent.

    Retain observations before legacy dedup, so a replay can reconcile a binding
    committed after the original receipt. Unmatched receipts stay uncorrelated.
    """
    from .family_pilot_receipts import record_verified_receipt
    record_verified_receipt(cur, provider_state=intent['state'], clinic_id=CLINIC,
        phone_id=PHONE, sender_digest=intent['contact'], provider_id=intent['provider_id'],
        digest_key=env['NEXUS_META_EVENT_DIGEST_KEY'].encode())
    cur.execute("""SELECT sender_digest,reply_payload FROM public.nexus_family_pilot_events
        WHERE clinic_id=%s AND event_digest=%s""", (CLINIC, intent['event']))
    previous = cur.fetchone()
    if previous is not None:
        require(previous[0] == intent['contact'])
        return
    cur.execute("""INSERT INTO public.nexus_family_pilot_meta_statuses
        (clinic_id,event_digest,provider_state) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
        (CLINIC, intent['event'], intent['state']))
    cur.execute("""INSERT INTO public.nexus_family_pilot_audit
        (clinic_id,event_digest,role,event_kind,outcome) VALUES (%s,%s,%s,%s,%s)""",
        (CLINIC, intent['event'], role, 'status', 'delivery_status'))
    cur.execute("""INSERT INTO public.nexus_family_pilot_events
        (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state)
        VALUES (%s,%s,%s,%s,%s::jsonb,%s)""",
        (CLINIC, intent['event'], intent['contact'], '', 'null', 'none'))


def reply(start_response, status, category):
    body = json.dumps({'status': category}, separators=(',', ':')).encode()
    start_response(status, [('Content-Type', 'application/json'), ('Content-Length', str(len(body))),
                            ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')])
    return [body]


def application(environ, start_response, env):
    # Mode is exclusive, never a fallback to OAuth, supervisor or booking routes.
    if environ.get('PATH_INFO') != PATH:
        return reply(start_response, '404 Not Found', 'consent_only_route')
    if environ.get('REQUEST_METHOD') != 'POST':
        return reply(start_response, '405 Method Not Allowed', 'post_required')
    try:
        require(not environ.get('QUERY_STRING', ''))
        require(environ.get('CONTENT_TYPE', '').lower().strip() in ('application/json', 'application/json; charset=utf-8'))
        length = environ.get('CONTENT_LENGTH', '')
        require(type(length) is str and len(length) <= 6 and length.isascii() and length.isdecimal())
        size = int(length)
        require(0 < size <= 256000)
        raw = environ['wsgi.input'].read(size)
        require(type(raw) is bytes and len(raw) == size)
        intent = parse(raw, environ.get('HTTP_X_HUB_SIGNATURE_256', ''), env, datetime.now(timezone.utc))
        persist(intent, env)
    except Exception:
        return reply(start_response, '503 Service Unavailable', 'consent_not_acknowledged')
    return reply(start_response, '200 OK', 'consent_intake_recorded')
