"""Default-off recorded questions after the existing committed text reply.

No endpoint, upload, migration, enrollment, Calendar action or speech input.
Only signed-ingress preference commands can enable audio for a participant.
The sender retains its existing patient-role and owner exclusions.
"""
from datetime import timedelta
import json
import hmac

from . import nia_audio as audio
from . import operator_whatsapp_send as operator
from .family_role_policy import allowed_patient_roles

FLAG = 'NEXUS_FAMILY_RECORDED_AUDIO_ENABLED'
PREFERENCE_TABLE = 'public.nexus_family_audio_preferences_v1'
SCHEMA_SQL = '''CREATE TABLE public.nexus_family_audio_preferences_v1 (
 clinic_id TEXT NOT NULL, contact_digest TEXT NOT NULL,
 audio_enabled BOOLEAN NOT NULL DEFAULT FALSE,
 last_event_digest TEXT NOT NULL CHECK(last_event_digest ~ '^[0-9a-f]{64}$'),
 last_seen_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 channel_closes_at TIMESTAMPTZ,
 PRIMARY KEY(clinic_id,contact_digest),
 FOREIGN KEY(clinic_id,contact_digest)
 REFERENCES public.nexus_family_pilot_contacts(clinic_id,contact_digest)
);
REVOKE ALL ON public.nexus_family_audio_preferences_v1 FROM PUBLIC;
'''

_COMMANDS = {'SO TEXTO': False, 'SÓ TEXTO': False,
             'AUDIO E TEXTO': True, 'ÁUDIO E TEXTO': True}
_PROMPTS = {
 ('visit', 'E primeira consulta (1) ou retorno (2)?'): (3, 'awaiting_visit_type'),
 ('visit', 'Responda 1 para primeira consulta ou 2 para retorno.'): (3, 'awaiting_visit_type'),
 ('exams', 'Vai apresentar exames? 1. Sim; 2. Nao; 3. Nao sei.'): (4, 'awaiting_exam_information'),
 ('exams', 'Responda 1 para sim, 2 para nao ou 3 para nao sei.'): (4, 'awaiting_exam_information'),
}
TEXT_ONLY = 'Vamos continuar somente por texto. Para receber audios novamente, envie AUDIO E TEXTO.'
AUDIO_AND_TEXT = 'Vamos continuar com audio e texto. Para receber somente texto, envie SO TEXTO.'


def preference_command(body, input_kind):
    """Input must already belong to a verified signed and enrolled message."""
    return _COMMANDS.get(body) if input_kind == 'text' else None


def preference_reply(enabled):
    if type(enabled) is not bool:
        raise ValueError('Explicit preference required')
    return AUDIO_AND_TEXT if enabled else TEXT_ONLY


def source_timestamp(raw):
    """Already verified single-message envelope; missing time disables audio."""
    try:
        obj = json.loads(raw, object_pairs_hook=operator._pairs)
        value = obj['entry'][0]['changes'][0]['value']['messages'][0]['timestamp']
        if type(value) is str and value.isascii() and value.isdecimal() and 10 <= len(value) <= 11:
            return int(value)
    except (ValueError, TypeError, KeyError, IndexError):
        pass
    return None


def observe_message(cur, *, clinic, contact, event, timestamp=None, preference=None, reset=False):
    """Same ingest transaction/contact lock as consent, dedup and reply.

    No DDL or grants. Ordinary messages create a disabled preference. Explicit
    re-consent resets the old audio opt-in. Duplicate events never reach here.
    """
    if ((preference is not None and type(preference) is not bool)
            or type(reset) is not bool or type(event) is not str or not audio._SHA.fullmatch(event)
            or (timestamp is not None and type(timestamp) is not int)):
        raise ValueError('Invalid protected audio preference')
    update = False if reset else preference
    cur.execute('INSERT INTO '+PREFERENCE_TABLE+' AS p '
        '(clinic_id,contact_digest,audio_enabled,last_event_digest,last_seen_at,channel_closes_at) '
        "VALUES(%s,%s,%s,%s,clock_timestamp(),to_timestamp(%s)+interval '24 hours') "
        'ON CONFLICT(clinic_id,contact_digest) '
        'DO UPDATE SET audio_enabled=CASE WHEN %s::boolean IS NULL THEN p.audio_enabled '
        'ELSE %s::boolean END,last_event_digest=EXCLUDED.last_event_digest,'
        'last_seen_at=EXCLUDED.last_seen_at,channel_closes_at=EXCLUDED.channel_closes_at',
        (clinic,contact,update is True,event,timestamp,update,update))


def select_question(stage, reply):
    """Exact persisted copy/stage only. No semantic guessing or terminal claims."""
    from .nia_home_menu import WELCOME
    if stage == 'main_menu' and reply == WELCOME:
        return 1, 'new_conversation'
    if reply == AUDIO_AND_TEXT:
        return 28, 'explicit_audio_opt_in_committed'
    return _PROMPTS.get((stage, reply))


def _config(env, clinic, sender):
    from psycopg.conninfo import make_conninfo
    audio.require(all(env.get(k) == '1' for k in
        (FLAG, 'NEXUS_META_FAMILY_PILOT_ENABLED', 'NEXUS_META_FAMILY_PILOT_SEND_ENABLED',
         'NEXUS_META_FAMILY_SEND_APPROVED')))
    audio.require(env.get('NEXUS_FAMILY_SEND_ALLOWED_ROLE') == 'PAI')
    audio.require(clinic == 'nexus-piloto'
        and type(sender) is str and operator._PHONE.fullmatch(sender) is not None)
    owner = env.get('NEXUS_META_ALLOWED_TEST_SENDER')
    from .solo_test_recipient_policy import permits_owner_patient
    audio.require(type(owner) is str and operator._PHONE.fullmatch(owner) is not None
        and (not hmac.compare_digest(owner, sender)
             or permits_owner_patient(env,clinic_id=clinic,sender=sender)))
    audio.require(env.get('NEXUS_META_TEST_PHONE_NUMBER_ID') == audio.PHONE)
    key = env.get('NEXUS_META_EVENT_DIGEST_KEY', '')
    audio.require(type(key) is str and len(key.encode()) >= 32)
    config = dict(clinic=clinic, recipient=sender, phone=audio.PHONE,
        key=key.encode(), meta_token=env.get('NEXUS_META_ACCESS_TOKEN', ''),
        version=env.get('NEXUS_META_GRAPH_VERSION', ''), audio_enabled=True,
        dsn=make_conninfo(env['NEXUS_META_POSTGRES_DSN'],
            sslmode='require', require_auth='scram-sha-256'))
    return config, allowed_patient_roles(env)


def _preflight(cur):
    """Inspect effective runtime privileges; never repair or grant at runtime."""
    needed = []
    for table,columns,privilege in (
        ('nexus_nia_audio_assets_v1',('phone_id','clip_id','asset_sha256','asset_size','state','media_id','updated_at'),'SELECT'),
        ('nexus_operator_whatsapp_attempts',('clinic_id','request_id','recipient_digest','payload_digest','claimed_at','state','provider_digest','error_code'),'SELECT'),
        ('nexus_operator_whatsapp_attempts',('clinic_id','request_id','recipient_digest','payload_digest','claimed_at','state'),'INSERT'),
        ('nexus_operator_whatsapp_attempts',('state','provider_digest','error_code'),'UPDATE'),
        ('nexus_operator_whatsapp_receipts',('clinic_id','provider_digest','recipient_digest','provider_state','observed_at','error_code'),'SELECT'),
        ('nexus_operator_whatsapp_receipts',('clinic_id','provider_digest','recipient_digest','provider_state','observed_at','error_code'),'INSERT')):
        needed.extend(('public.'+table,column,privilege) for column in columns)
    # Static relation/column/privilege literals only; values never come from a request.
    values=','.join("('%s','%s','%s')" % row for row in needed)
    cur.execute("SELECT current_user='nexus_pilot_runtime_v1' "
        "AND current_database()='nexus_whatsapp_inbox_teste' "
        'AND NOT EXISTS(SELECT 1 FROM (VALUES '+values+
        ') AS required(relation_name,column_name,privilege) WHERE NOT '
        'has_column_privilege(current_user,relation_name,column_name,privilege))')
    audio.require(cur.fetchone() == (True,))


def _current(cur, config, contact, event, roles):
    # Match ingest's contact-first row locking. These locks stay held through
    # the one audio HTTP attempt, serializing STOP/preference/new-turn commits.
    cur.execute('SELECT role,consent_confirmed FROM public.nexus_family_pilot_contacts '
        'WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE', (config['clinic'],contact))
    row = cur.fetchone()
    audio.require(row is not None and row[0] in roles and row[1] is True)
    cur.execute('SELECT stage FROM public.nexus_family_pilot_sessions '
        'WHERE clinic_id=%s AND contact_digest=%s FOR SHARE', (config['clinic'],contact))
    session = cur.fetchone()
    audio.require(session is not None and session[0] not in ('stopped','booked'))
    cur.execute('SELECT audio_enabled,last_event_digest,last_seen_at,channel_closes_at FROM '+PREFERENCE_TABLE+
        ' WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE', (config['clinic'],contact))
    preference = cur.fetchone()
    audio.require(preference is not None and preference[0] is True and preference[1] == event)
    cur.execute('SELECT e.reply_text,e.delivery_state FROM public.nexus_family_pilot_events e '
        'WHERE e.clinic_id=%s AND e.event_digest=%s AND e.sender_digest=%s '
        'AND EXISTS(SELECT 1 FROM public.nexus_family_reply_refs r '
        'WHERE r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest) FOR SHARE OF e',
        (config['clinic'],event,contact))
    reply = cur.fetchone()
    audio.require(reply is not None and reply[1] == 'accepted')
    choice = select_question(session[0],reply[0])
    audio.require(choice is not None)
    cur.execute('SELECT opens_at,closes_at FROM public.nexus_family_pilot_window '
        'WHERE clinic_id=%s FOR SHARE', (config['clinic'],))
    window = cur.fetchone()
    cur.execute('SELECT clock_timestamp()')
    now = cur.fetchone()[0]
    audio.require(window is not None and window[0] <= now < window[1])
    # The held latest-event row is written only by signed fresh ingress.
    # It authorizes this immediate follow-up, never a later proactive message.
    seen = audio._aware(preference[2])
    audio.require(seen <= now and now-seen < timedelta(seconds=60))
    channel_end = audio._aware(preference[3])
    audio.require(channel_end-timedelta(hours=24) <= now+timedelta(seconds=60))
    deadline = min(window[1],seen+timedelta(seconds=60),channel_end)
    audio.require(now+timedelta(seconds=30) < deadline)
    return choice, deadline, now


def send_after_text_once(env, *, clinic_id, sender, event_digest):
    """Internal sender continuation. Re-reads DB proof, never trusts a DTO.

    Audio failures preserve the already sent text. The operator attempt ledger
    owns audio idempotency; a lost receipt/COMMIT is never permission to resend.
    """
    if env.get(FLAG) != '1':
        return {'state':'disabled', 'external_attempts_this_call':0}
    try:
        config,roles = _config(env,clinic_id,sender)
        audio.require(type(event_digest) is str and audio._SHA.fullmatch(event_digest) is not None)
        contact = operator._digest(config,'family_contact',clinic_id,sender)
        from .google_service_scram_pg import connect_service
        def connect():
            return connect_service(config['dsn'],connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000')
        catalog = audio.approved_catalog()
        # All locks are retained until send_recorded_audio_once returns. Its
        # attempt/result transactions use the existing separate operator ledger.
        with connect() as con,con.cursor() as cur:
            _preflight(cur)
            choice,_,_ = _current(cur,config,contact,event_digest,roles)
            clip = catalog.clip(choice[0])
            media = audio.MediaRegistry(connect).lookup(clip)
            wire = audio.MetaAudioTransport(config,enabled=True)
            def state_loader():
                current,deadline,_ = _current(cur,config,contact,event_digest,roles)
                audio.require(current == choice)
                return audio.AudioState(sender,clip.clip_id,event_digest,deadline,
                    True,True,False,True,frozenset((choice[1],'paired_text_accepted')))
            return audio.send_recorded_audio_once(config,clip=clip,media_id=media,
                source_event=event_digest,state_loader=state_loader,wire=wire,
                clock=lambda:_database_now(cur),request_id='nia-'+event_digest,enabled=True)
    except Exception:
        # Even failure after a provider attempt must not trigger a text replay
        # or claim that zero external effects happened.
        return {'state':'audio_unconfirmed_text_preserved', 'retry_allowed':False}


def _database_now(cur):
    cur.execute('SELECT clock_timestamp()')
    return cur.fetchone()[0]


def record_verified_audio_status(raw, clinic_id, env):
    """Only call after original-byte Meta HMAC/route verification.

    Exact single-status family envelope. No sends, grants or raw IDs stored.
    Receipt handling continues after STOP; consent is required for sending,
    not for retaining a delivery result for an already attempted message.
    """
    if env.get(FLAG) != '1':
        return False
    from .family_pilot_pg import _parse
    event = _parse(raw,phone_id=audio.PHONE)
    if event['kind'] != 'status':
        return False
    # Leave owner/operator receipts to their original handler.
    if event['sender'] == env.get('NEXUS_META_ALLOWED_TEST_SENDER'):
        return False
    config,roles = _config(env,clinic_id,event['sender'])
    contact = operator._digest(config,'family_contact',clinic_id,event['sender'])
    from .google_service_scram_pg import connect_service
    with connect_service(config['dsn'],connect_timeout=5) as con,con.cursor() as cur:
        _preflight(cur)
        cur.execute('SELECT role FROM public.nexus_family_pilot_contacts '
            'WHERE clinic_id=%s AND contact_digest=%s',(clinic_id,contact))
        row = cur.fetchone()
        if row is None or row[0] not in roles:
            return False
    recipient = operator._digest(config,'operator-recipient',clinic_id,event['sender'])
    receipt = operator._operator_receipt(dict(recipient_id=event['sender'],
        id=event['provider_id'],status=event['status']),config,recipient)
    audio.require(receipt is not None)
    return operator._store_operator_receipts(config,recipient,[receipt],batch=False,other_items=False)
