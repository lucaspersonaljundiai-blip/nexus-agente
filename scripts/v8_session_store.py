"""Durable private V8 intake, transport journals and once-only booking claims.

Connections and current authority are injected. Importing this module performs
no I/O. The receiver may append raw inbox envelopes only; the worker MUST verify
the Meta signature and action independently before committing a transition.
The owner applies v8_durable_session.sql separately. No provider request, START,
grant, credential refresh, legacy update, or automatic retry lives here.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re

from .v7_conversation import from_dict, to_dict
from .v8_private_resume import resumed_conversation, source_state_sha256
from .v8_session_image import validate_presentation
from .v8_session_presentation import presentation_event_ref


_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z')
_HASH = re.compile(r'[0-9a-f]{64}\Z')
_SIGNATURE = re.compile(r'sha256=[0-9a-f]{64}\Z')
_WAMID = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
_RUN = re.compile(r'nia-v6-v7-v8-[a-z0-9][a-z0-9-]{0,59}\Z')
_BOOKING_RUN = re.compile(r'nia-v6-v7-epoch-[0-9a-f]{24}\Z')
_BINDING_FIELDS = frozenset(('clinic_id', 'sender_digest', 'calendar_id', 'patient_sender',
    'professional_sender', 'phone_id', 'professional_id', 'unit_id'))
PHASES = frozenset(('NEEDS_OFFER', 'OFFERED', 'SELECTED', 'AWAITING_PROFESSIONAL',
    'APPROVED', 'NEEDS_REOFFER', 'BOOKING', 'BOOKED', 'HOLD', 'EXPIRED'))
_NEXT = {
    'NEEDS_OFFER': {'OFFERED', 'NEEDS_REOFFER', 'HOLD', 'EXPIRED'},
    'OFFERED': {'SELECTED', 'NEEDS_REOFFER', 'HOLD', 'EXPIRED'},
    'SELECTED': {'SELECTED', 'AWAITING_PROFESSIONAL', 'APPROVED', 'NEEDS_OFFER', 'NEEDS_REOFFER', 'HOLD', 'EXPIRED'},
    'AWAITING_PROFESSIONAL': {'APPROVED', 'NEEDS_OFFER', 'NEEDS_REOFFER', 'HOLD', 'EXPIRED'},
    'APPROVED': {'BOOKING', 'NEEDS_REOFFER', 'HOLD', 'EXPIRED'},
    'NEEDS_REOFFER': {'NEEDS_OFFER', 'HOLD', 'EXPIRED'},
    'BOOKING': {'BOOKED', 'HOLD'}, 'BOOKED': set(), 'HOLD': set(), 'EXPIRED': set(),
}
_EPOCH_NEXT = {
    'CLAIMED': {'PROVISION_ATTEMPTED', 'REFRESH_ATTEMPTED'},
    'PROVISION_ATTEMPTED': {'PREPARED'}, 'PREPARED': {'START_ATTEMPTED'},
    'START_ATTEMPTED': {'RUNNING'}, 'RUNNING': {'EXECUTE_ATTEMPTED'},
    'EXECUTE_ATTEMPTED': set(), 'REFRESH_ATTEMPTED': {'CLOSED'},
    'STOP_ATTEMPTED': {'CLOSED', 'HOLD'}, 'HOLD': {'STOP_ATTEMPTED'}, 'CLOSED': set(),
}
_SESSION_COLUMNS = ('session_id,clinic_id,sender_digest,calendar_id,binding_json,answers_json,'
    'audio_enabled,confirmed_at,expires_at,self_review_approved,binding_hash,source_run_id,'
    'carried_run_id,source_revision,source_state_sha256,carried_state_sha256,phase,generation,'
    'revision,state_json,created_at,updated_at')
_OUTBOX_COLUMNS = ('message_key,session_revision,generation,phase,context_sha256,payload_json,'
    'actions_json,payload_sha256,expires_at,state,provider_id,created_at,attempted_at,completed_at')
_EPOCH_COLUMNS = 'epoch_id,purpose,phase,config_json,policy_revision,outcome_json,created_at,updated_at'


class SessionStoreUnavailable(RuntimeError):
    """A fixed categorical error without private details."""


class _Denied(Exception):
    pass


def _require(value, reason='invalid_request'):
    if value is not True:
        raise _Denied(reason)


def _ref(value):
    return type(value) is str and _REF.fullmatch(value) is not None


def _digest(value):
    return type(value) is str and _HASH.fullmatch(value) is not None


def _json(value, limit=65536):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)
    _require(len(raw.encode('ascii')) <= limit, 'document_too_large')
    return raw


def _hash(value):
    return hashlib.sha256(_json(value).encode('ascii')).hexdigest()


def _iso(value):
    return value.astimezone(timezone.utc).isoformat() if value is not None else None


def _time(value):
    _require(type(value) is str, 'invalid_timestamp')
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise _Denied('invalid_timestamp') from None
    _require(parsed.utcoffset() == timedelta(0), 'noncanonical_timestamp')
    # State uses datetime.isoformat(); signed protocol metadata uses fixed
    # microseconds and Z. Accept these two exact UTC forms without rewriting
    # signed action bytes, accepting arbitrary offsets, or accepting naive time.
    protocol_utc = parsed.isoformat(timespec='microseconds').replace('+00:00', 'Z')
    _require(value in (_iso(parsed), protocol_utc), 'noncanonical_timestamp')
    return parsed


def initial_state():
    return dict(options=[], offer_expires_at=None, selected_slot=None,
        selection_event_digest=None, confirmation_event_digest=None,
        professional_event_digest=None, professional_expires_at=None,
        booking=None, last_user_at=None)


def _validate_binding(binding):
    _require(type(binding) is dict and set(binding) == _BINDING_FIELDS, 'exact_binding_required')
    _require(all(type(v) is str for v in binding.values()), 'invalid_binding')
    _require(all(_ref(binding[k]) for k in ('clinic_id', 'professional_id', 'unit_id')),
             'invalid_binding')
    _require(_digest(binding['sender_digest']), 'invalid_binding')
    _require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@-]{2,250}', binding['calendar_id']) is not None
             and binding['calendar_id'].lower() not in ('primary', 'default', 'personal', 'principal'),
             'isolated_calendar_required')
    if os.environ.get('NEXUS_V8_MULTI_PATIENT') == 'YES':
        # Multi-patient mode (owner order 03/12): any patient number, one clinic phone.
        _require(re.fullmatch(r'[1-9][0-9]{9,14}', binding['patient_sender']) is not None
                 and re.fullmatch(r'[1-9][0-9]{9,14}', binding['professional_sender']) is not None
                 and re.fullmatch(r'[0-9]{8,20}', binding['phone_id']) is not None,
                 'valid_multi_patient_binding_required')
        return
    _require(binding['patient_sender'] == binding['professional_sender'] == '5511995814886'
             and binding['phone_id'] == '1368227223044885', 'explicit_solo_test_binding_required')


def _validate_state(state, phase):
    _require(type(state) is dict and phase in PHASES, 'invalid_state')
    _json(state)
    required = set(initial_state())
    _require(required <= set(state), 'incomplete_state')
    options = state['options']
    _require(type(options) is list and len(options) <= 8, 'invalid_options')
    seen, starts = set(), set()
    for option in options:
        _require(type(option) is dict and set(option) == {'slot_id', 'start', 'end'}
                 and _ref(option['slot_id']), 'invalid_option')
        start, end = _time(option['start']), _time(option['end'])
        _require(end - start == timedelta(minutes=30) and option['slot_id'] not in seen
                 and start not in starts, 'invalid_option')
        seen.add(option['slot_id']); starts.add(start)
    for name in ('offer_expires_at', 'professional_expires_at', 'last_user_at'):
        if state[name] is not None:
            _time(state[name])
    proofs = []
    for name in ('selection_event_digest', 'confirmation_event_digest', 'professional_event_digest'):
        if state[name] is not None:
            _require(_digest(state[name]), 'invalid_event_proof')
            proofs.append(state[name])
    _require(len(proofs) == len(set(proofs)), 'roles_require_distinct_events')
    if state['selected_slot'] is not None:
        _require(type(state['selected_slot']) is str and state['selected_slot'] in seen,
                 'selected_slot_not_offered')
    if phase in ('OFFERED', 'SELECTED', 'AWAITING_PROFESSIONAL', 'APPROVED', 'BOOKING', 'BOOKED'):
        _require(bool(options) and state['offer_expires_at'] is not None, 'offer_required')
    if phase in ('SELECTED', 'AWAITING_PROFESSIONAL', 'APPROVED', 'BOOKING', 'BOOKED'):
        _require(state['selected_slot'] is not None and state['selection_event_digest'] is not None,
                 'selection_required')
    if phase in ('AWAITING_PROFESSIONAL', 'APPROVED', 'BOOKING', 'BOOKED'):
        _require(state['confirmation_event_digest'] is not None
                 and state['professional_expires_at'] is not None, 'patient_confirmation_required')
    if phase in ('APPROVED', 'BOOKING', 'BOOKED'):
        _require(state['professional_event_digest'] is not None
                 and state.get('professional_decision') == 'APPROVE', 'professional_event_required')
    if phase == 'BOOKED':
        _require(type(state['booking']) is dict and state['booking'].get('status') == 'CONFIRMED'
                 and type(state['booking'].get('event_id')) is str, 'verified_booking_required')


def _snapshot_row(row):
    if row is None:
        return None
    value = dict(zip(('session_id', 'clinic_id', 'sender_digest', 'calendar_id', 'binding', 'answers',
        'audio_enabled', 'confirmed_at', 'expires_at', 'self_review_approved', 'binding_hash',
        'source_run_id', 'carried_run_id', 'source_revision', 'source_state_sha256',
        'carried_state_sha256', 'phase', 'generation', 'revision', 'state', 'created_at', 'updated_at'), row))
    for key in ('confirmed_at', 'expires_at', 'created_at', 'updated_at'):
        value[key] = _iso(value[key])
    for key in ('patient_sender', 'professional_sender', 'phone_id', 'professional_id', 'unit_id'):
        value[key] = value['binding'][key]
    value['last_user_at'] = value['state'].get('last_user_at')
    return value


def _message_row(row):
    if row is None:
        return None
    value = dict(zip(('message_key', 'session_revision', 'generation', 'phase', 'context_sha256',
        'payload', 'actions', 'payload_sha256', 'expires_at', 'state', 'provider_id',
        'created_at', 'attempted_at', 'completed_at'), row))
    for key in ('expires_at', 'created_at', 'attempted_at', 'completed_at'):
        value[key] = _iso(value[key])
    return value


def _presentations_for_messages(cur, session_id, messages):
    """Attach owner-only immutable metadata, never infer it from wire payload."""
    if not messages:
        return messages
    expected = {presentation_event_ref(message['message_key']): message for message in messages}
    _require(len(expected) == len(messages), 'ambiguous_message_identity')
    cur.execute('SELECT event_ref,event_kind,data_json FROM nexus_v7_test.v8_session_events '
                'WHERE session_id=%s AND event_ref=ANY(%s)', (session_id, list(expected)))
    seen = set()
    for reference, kind, data in cur.fetchall():
        _require(reference in expected and reference not in seen
                 and kind == 'MESSAGE_PRESENTATION' and type(data) is dict
                 and set(data) == {'message_key', 'presentation', 'presentation_hmac'},
                 'presentation_record_invalid')
        message = expected[reference]
        _require(data['message_key'] == message['message_key']
                 and _digest(data['presentation_hmac'])
                 and validate_presentation(data['presentation']) == data['presentation'],
                 'presentation_binding_invalid')
        message.update(presentation=data['presentation'], presentation_hmac=data['presentation_hmac'])
        seen.add(reference)
    return messages


def _epoch_row(row):
    if row is None:
        return None
    value = dict(zip(('epoch_id', 'purpose', 'phase', 'config', 'policy_revision', 'outcome',
                      'created_at', 'updated_at'), row))
    value['created_at'], value['updated_at'] = _iso(value['created_at']), _iso(value['updated_at'])
    return value


def _context(snapshot, message_key=''):
    # Transport bookkeeping must not invalidate a safe, still-unsent prompt.
    # Its semantic selection/proof/deadline remains pinned independently.
    fields = ('options', 'offer_expires_at', 'selected_slot', 'selection_event_digest',
              'confirmation_event_digest', 'professional_event_digest', 'professional_expires_at', 'booking')
    semantic = {name: snapshot['state'].get(name) for name in fields}
    if message_key.startswith('status:'):
        semantic['status_event_digest'] = snapshot['state'].get('status_event_digest')
    return _hash({'phase': snapshot['phase'], 'generation': snapshot['generation'], 'state': semantic})


def _uncertain(value):
    if type(value) is str:
        return 'UNKNOWN' in value.upper() or 'PENDING_RECONCILIATION' in value.upper()
    if type(value) is dict:
        return any(_uncertain(v) for v in value.values())
    if type(value) is list:
        return any(_uncertain(v) for v in value)
    return False


def _no_credentials(value):
    if type(value) is dict:
        for key, child in value.items():
            _require(type(key) is str and not any(part in key.lower() for part in
                ('password', 'secret', 'token', 'dsn', 'database_url', 'encryption_key', 'digest_key', 'index_key')),
                'credential_material_forbidden')
            _no_credentials(child)
    elif type(value) is list:
        for child in value:
            _no_credentials(child)


def error_code(error):
    """Fixed-shape diagnostic for logs: exception class + SQLSTATE. Never the exception text (it can quote values)."""
    import re as _re
    code = getattr(error, 'sqlstate', None)
    code = code if isinstance(code, str) and _re.fullmatch(r'[0-9A-Z]{5}', code) else 'NONE'
    name = type(error).__name__
    return (name if _re.fullmatch(r'[A-Za-z0-9_]{1,40}', name) else 'Error') + '_' + code

class V8SessionStore:
    def __init__(self, connect, *, current_authority, enabled=False):
        if not callable(connect) or not callable(current_authority) or type(enabled) is not bool:
            raise ValueError('Injected private session dependencies required')
        self.connect, self.authority, self.enabled = connect, current_authority, enabled

    def _allowed(self):
        _require(self.enabled and self.authority() is True, 'authority_unavailable')

    @contextmanager
    def owner_transaction(self):
        """Trusted owner-only integration escape hatch; caller owns SQL semantics.

        Use the named CAS/claim methods for effects requiring an uncertainty
        result. A commit error from this context is propagated, never retried.
        """
        self._allowed()
        with closing(self.connect()) as conn:
            _require(conn.autocommit is False, 'transaction_required')
            with conn, conn.cursor() as cur:
                yield cur
                self._allowed()

    @contextmanager
    def leader_lock(self, session_id):
        self._allowed(); _require(_ref(session_id))
        with closing(self.connect()) as conn:
            _require(conn.autocommit is False, 'transaction_required')
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))", ('v8-session:' + session_id,))
                acquired = cur.fetchone() == (True,)
                conn.commit()
                try:
                    yield acquired
                finally:
                    if acquired:
                        cur.execute("SELECT pg_advisory_unlock(hashtextextended(%s,0))", ('v8-session:' + session_id,))
                        conn.commit()

    def _write(self, action):
        conn, committing = None, False
        try:
            self._allowed()
            conn = self.connect()
            _require(conn.autocommit is False, 'transaction_required')
            with conn.cursor() as cur:
                result, changed = action(cur)
                if not changed:
                    conn.rollback()
                    return result
                self._allowed()
            committing = True
            conn.commit()
            return result
        except _Denied as error:
            result = {'status': 'DENIED', 'reason': str(error)}
        except Exception as error:
            # the commit-unknown shape is a frozen contract: it carries no extra keys
            result = ({'status': 'COMMIT_UNKNOWN_NO_RETRY'} if committing
                      else {'status': 'NOT_COMMITTED', 'cause': error_code(error)})
        finally:
            if conn is not None:
                if not committing:
                    try: conn.rollback()
                    except Exception: pass
                try: conn.close()
                except Exception: pass
        return result

    def _read(self, action):
        try:
            self._allowed()
            with closing(self.connect()) as conn:
                _require(conn.autocommit is False, 'transaction_required')
                with conn, conn.cursor() as cur:
                    return action(cur)
        except Exception:
            raise SessionStoreUnavailable('session_read_unavailable') from None

    @staticmethod
    def _session(cur, session_id, *, locked=False):
        _require(_ref(session_id))
        cur.execute('SELECT ' + _SESSION_COLUMNS + ' FROM nexus_v7_test.v8_session_sessions '
                    'WHERE session_id=%s' + (' FOR UPDATE' if locked else ''), (session_id,))
        snapshot = _snapshot_row(cur.fetchone())
        if snapshot is not None and snapshot['audio_enabled'] is True:
            # Audio rendering is enabled only for a verified fresh V2 origin.
            # The original False snapshots and their historical hashes are exact.
            cur.execute('SELECT i.protocol_version,i.state_json FROM nexus_v7_test.v8_session_sessions s '
                'JOIN nexus_v7_test.v8_intake_states i ON i.intake_id=s.fresh_intake_id '
                "WHERE s.session_id=%s AND s.origin_kind='FRESH_INTAKE'", (session_id,))
            origin = cur.fetchone()
            if (origin is not None and origin[0] == 2
                    and origin[1].get('protocol_version') == 2
                    and origin[1].get('mode') == 'audio' and origin[1].get('stage') == 'COMPLETE'):
                snapshot['audio_protocol_version'] = 2
        return snapshot

    @staticmethod
    def _now(cur):
        cur.execute('SELECT clock_timestamp()')
        return cur.fetchone()[0]

    def latest_for_sender(self, *, clinic_id, sender_digest, calendar_id):
        """Newest session id of this exact sender (read-only); None if there is none."""
        def read(cur):
            _require(_ref(clinic_id) and _digest(sender_digest) and type(calendar_id) is str)
            cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_sessions '
                'WHERE (clinic_id,sender_digest,calendar_id)=(%s,%s,%s) '
                'ORDER BY created_at DESC,session_id DESC LIMIT 1', (clinic_id, sender_digest, calendar_id))
            row = cur.fetchone()
            return None if row is None else row[0]
        return self._read(read)

    def pilot_identifiers(self, *, clinic_id, calendar_id):
        """(professional_id, unit_id) of the clinic's oldest session (read-only); None if there is none."""
        def read(cur):
            _require(_ref(clinic_id) and type(calendar_id) is str)
            cur.execute("SELECT binding_json->>'professional_id',binding_json->>'unit_id' "
                'FROM nexus_v7_test.v8_session_sessions WHERE clinic_id=%s AND calendar_id=%s '
                "AND binding_json ? 'professional_id' AND binding_json ? 'unit_id' "
                'ORDER BY created_at ASC,session_id ASC LIMIT 1', (clinic_id, calendar_id))
            row = cur.fetchone()
            return None if row is None or not _ref(row[0]) or not _ref(row[1]) else (row[0], row[1])
        return self._read(read)

    def snapshot(self, session_id):
        return self._read(lambda cur: self._session(cur, session_id))

    @staticmethod
    def _event(cur, session_id, event_ref, event_kind, before, after, data, inbox=None):
        _require(_ref(event_ref) and _ref(event_kind), 'invalid_event_reference')
        if inbox is not None:
            _require(_digest(inbox), 'invalid_inbox_reference')
        cur.execute('INSERT INTO nexus_v7_test.v8_session_events '
            '(session_id,event_ref,event_kind,from_revision,to_revision,inbox_event_digest,data_json) '
            'VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
            (session_id, event_ref, event_kind, before, after, inbox, _json(data)))

    def adopt_legacy_once(self, session_id, *, source_run_id, carried_run_id,
                          expected_source_revision, expected_source_sha256, binding, self_review_approved):
        def action(cur):
            _require(_ref(session_id) and type(expected_source_revision) is int
                     and expected_source_revision > 0 and _digest(expected_source_sha256))
            _require(type(source_run_id) is str and _RUN.fullmatch(source_run_id) is not None
                     and type(carried_run_id) is str and _RUN.fullmatch(carried_run_id) is not None
                     and source_run_id != carried_run_id, 'legacy_lineage_required')
            _validate_binding(binding)
            _require(self_review_approved is True, 'explicit_self_review_optin_required')
            # Serialize the single adoption without changing either legacy run.
            cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                        ('v8-adopt:' + source_run_id,))
            existing = self._session(cur, session_id, locked=True)
            if existing is not None:
                exact = (existing['binding'] == binding and existing['source_run_id'] == source_run_id
                    and existing['carried_run_id'] == carried_run_id
                    and existing['source_revision'] == expected_source_revision
                    and existing['source_state_sha256'] == expected_source_sha256)
                return {'status': 'ALREADY_ADOPTED' if exact else 'CONFLICT', 'session': existing}, False
            cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_sessions '
                        'WHERE source_run_id=%s OR carried_run_id=%s', (source_run_id, carried_run_id))
            if cur.fetchone() is not None:
                return {'status': 'CONFLICT'}, False
            cur.execute('SELECT source_run_id,clinic_id,sender_digest,calendar_id,source_revision,'
                'source_state_sha256,target_state_sha256,transferred_at FROM nexus_v7_test.intake_resumptions '
                'WHERE target_run_id=%s FOR SHARE', (carried_run_id,))
            lineage = cur.fetchone()
            _require(lineage is not None and lineage[:6] == (source_run_id, binding['clinic_id'],
                binding['sender_digest'], binding['calendar_id'], expected_source_revision,
                expected_source_sha256), 'legacy_provenance_mismatch')
            for run_id in sorted((source_run_id, carried_run_id)):
                cur.execute('SELECT clinic_id,calendar_id,fence_state,relay_enabled,consent_current,'
                    'calendar_exclusive FROM nexus_v6_test.runs WHERE run_id=%s FOR SHARE', (run_id,))
                _require(cur.fetchone() == (binding['clinic_id'], binding['calendar_id'], 'CLOSED',
                    False, True, True), 'legacy_run_not_closed')
            docs = {}
            for run_id in (source_run_id, carried_run_id):
                cur.execute('SELECT state_json FROM nexus_v7_test.conversations WHERE run_id=%s '
                    'AND clinic_id=%s AND sender_digest=%s FOR SHARE',
                    (run_id, binding['clinic_id'], binding['sender_digest']))
                row = cur.fetchone(); _require(row is not None, 'legacy_intake_missing')
                docs[run_id] = to_dict(from_dict(row[0]))
            source = from_dict(docs[source_run_id])
            carried = from_dict(docs[carried_run_id])
            _require(source.revision == expected_source_revision
                and source_state_sha256(docs[source_run_id]) == expected_source_sha256
                and _hash(docs[carried_run_id]) == lineage[6]
                and to_dict(resumed_conversation(docs[source_run_id])) == docs[carried_run_id]
                and carried.audio_enabled is False, 'legacy_checkpoint_mismatch')
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s AND clinic_id=%s "
                "AND sender_digest=%s AND stage='welcome' AND kind='audio' AND state='ACCEPTED' "
                "AND delivery_state IN ('DELIVERED','READ'))", (source_run_id, binding['clinic_id'], binding['sender_digest']))
            _require(cur.fetchone() == (True,), 'legacy_opening_unverified')
            cur.execute('SELECT min(i.created_at) FROM nexus_v7_test.inbox i '
                'JOIN nexus_v7_test.outbox o ON (o.run_id,o.clinic_id,o.sender_digest,o.revision)='
                '(i.run_id,i.clinic_id,i.sender_digest,i.prompt_revision) '
                "WHERE i.run_id=%s AND i.clinic_id=%s AND i.sender_digest=%s AND i.prompt_revision=%s "
                "AND i.choice='1' AND o.stage=%s AND o.kind='text' AND o.state='ACCEPTED'",
                (source_run_id, binding['clinic_id'], binding['sender_digest'], source.revision - 2,
                 'review_' + source.answers[-1][0]))
            confirmed_at = cur.fetchone()[0]
            at = self._now(cur)
            _require(confirmed_at is not None and confirmed_at <= lineage[7] <= at
                     and at < confirmed_at + timedelta(hours=24), 'legacy_intake_expired_or_unverified')
            for run_id in (source_run_id, carried_run_id):
                cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s),'
                    "EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE'),"
                    'EXISTS(SELECT 1 FROM nexus_v7_test.medical_approvals WHERE run_id=%s),'
                    "EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN')),"
                    "EXISTS(SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN')),"
                    'EXISTS(SELECT 1 FROM nexus_v6_test.offers WHERE run_id=%s AND expires_at>clock_timestamp())',
                    (run_id,) * 6)
                _require(cur.fetchone() == (False,) * 6, 'legacy_effects_not_reconciled')
            cur.execute("SELECT to_regclass('nexus_v6_test.media_attempts')")
            if cur.fetchone()[0] is not None:
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts WHERE run_id IN (%s,%s) "
                            "AND state IN ('ATTEMPTED','UNKNOWN'))", (source_run_id, carried_run_id))
                _require(cur.fetchone() == (False,), 'legacy_media_uncertain')
            expires_at = confirmed_at + timedelta(hours=24)
            immutable = dict(session_id=session_id, binding=binding, answers=dict(carried.answers),
                audio_enabled=carried.audio_enabled, confirmed_at=_iso(confirmed_at),
                expires_at=_iso(expires_at), self_review_approved=True)
            cur.execute('INSERT INTO nexus_v7_test.v8_session_sessions '
                '(session_id,clinic_id,sender_digest,calendar_id,binding_json,answers_json,audio_enabled,'
                'confirmed_at,expires_at,self_review_approved,binding_hash,source_run_id,carried_run_id,'
                'source_revision,source_state_sha256,carried_state_sha256,phase,generation,revision,state_json) '
                "VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,TRUE,%s,%s,%s,%s,%s,%s,'NEEDS_OFFER',0,0,%s::jsonb)",
                (session_id, binding['clinic_id'], binding['sender_digest'], binding['calendar_id'],
                 _json(binding), _json(immutable['answers']), carried.audio_enabled, confirmed_at, expires_at,
                 _hash(immutable), source_run_id, carried_run_id, expected_source_revision,
                 expected_source_sha256, lineage[6], _json(initial_state())))
            self._event(cur, session_id, 'adopt:' + carried_run_id, 'LEGACY_ADOPTED', 0, 0,
                        dict(source_run_id=source_run_id, carried_run_id=carried_run_id,
                             source_state_sha256=expected_source_sha256, carried_state_sha256=lineage[6]))
            return {'status': 'ADOPTED', 'session': self._session(cur, session_id)}, True
        return self._write(action)

    def mailbox_replay_status(self, *, raw, event_digest, **scope):
        from .v8_message_history import mailbox_receipt
        return self._read(lambda cur:mailbox_receipt(cur,raw=raw,event_digest=event_digest,**scope))

    def routed_receipt(self, *, raw, signature, event_digest, **scope):
        from .v8_message_history import routed_receipt
        return self._read(lambda cur:routed_receipt(cur,raw=raw,signature=signature,event_digest=event_digest,**scope))

    def enqueue_raw(self, session_id, *, raw, signature, event_digest, history_scope=None, mailbox_guard=False):
        """Append transport bytes only. Signature/role verification belongs to callers."""
        def action(cur):
            _require(type(raw) is bytes and 0 < len(raw) <= 32768 and _digest(event_digest)
                     and type(signature) is str and _SIGNATURE.fullmatch(signature) is not None,
                     'invalid_envelope')
            target=self._session(cur, session_id)
            _require(target is not None, 'session_unavailable')
            if history_scope is not None:
                from .v8_message_history import routed_receipt
                _require(set(history_scope)=={'clinic_id','calendar_id','phone_id','sender_digest'}
                         and all(target[k]==v for k,v in history_scope.items()),'history_scope_mismatch')
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-message:'+event_digest,))
                previous=routed_receipt(cur,raw=raw,signature=signature,event_digest=event_digest,**history_scope)
                if previous['status']!='NOT_FOUND':
                    return previous,False
                # Owner routing may consume an exact mailbox receipt, but
                # neither role may route a conflicting envelope with that ID.
                from .v8_message_history import mailbox_receipt
                mailbox=mailbox_receipt(cur,event_digest=event_digest,raw=raw,**history_scope)
                if mailbox=='CONFLICT':
                    return {'status':'CONFLICT'},False
                if mailbox_guard and mailbox=='MATCH':
                    return {'status':'ALREADY_ENQUEUED'},False
            digest = hashlib.sha256(raw).hexdigest()
            cur.execute('INSERT INTO nexus_v7_test.v8_session_inbox '
                '(session_id,event_digest,raw,signature,raw_sha256) VALUES(%s,%s,%s,%s,%s) '
                'ON CONFLICT DO NOTHING RETURNING event_digest', (session_id, event_digest, raw, signature, digest))
            if cur.fetchone() is not None:
                return {'status': 'ENQUEUED', 'event_digest': event_digest}, True
            cur.execute('SELECT raw_sha256,signature FROM nexus_v7_test.v8_session_inbox '
                        'WHERE session_id=%s AND event_digest=%s', (session_id, event_digest))
            return {'status': 'ALREADY_ENQUEUED' if cur.fetchone() == (digest, signature) else 'CONFLICT'}, False
        return self._write(action)

    def pending_inputs(self, session_id, limit=50):
        def read(cur):
            _require(_ref(session_id) and type(limit) is int and 1 <= limit <= 100)
            cur.execute('SELECT i.event_digest,i.raw,i.signature,i.created_at '
                'FROM nexus_v7_test.v8_session_inbox i WHERE i.session_id=%s AND NOT EXISTS('
                'SELECT 1 FROM nexus_v7_test.v8_session_events e WHERE e.session_id=i.session_id '
                'AND e.inbox_event_digest=i.event_digest) ORDER BY i.created_at,i.event_digest LIMIT %s', (session_id, limit))
            return [dict(event_digest=r[0], raw=bytes(r[1]), signature=r[2], created_at=_iso(r[3])) for r in cur.fetchall()]
        return self._read(read)

    def commit_transition(self, session_id, *, expected_revision, phase, generation, state,
                          event_ref, event_kind='TRANSITION', inbox_event_digest=None, release_change_id=None):
        def action(cur):
            _require(type(expected_revision) is int and expected_revision >= 0
                     and type(generation) is int and generation >= 0)
            _validate_state(state, phase)
            fingerprint = _hash(dict(revision=expected_revision, phase=phase, generation=generation,
                state=state, event_kind=event_kind, inbox=inbox_event_digest))
            current = self._session(cur, session_id, locked=True)
            _require(current is not None, 'session_unavailable')
            cur.execute('SELECT data_json FROM nexus_v7_test.v8_session_events '
                'WHERE session_id=%s AND event_ref=%s', (session_id, event_ref))
            replay = cur.fetchone()
            if replay:
                return {'status': 'ALREADY_COMMITTED' if replay[0].get('request_sha256') == fingerprint else 'CONFLICT',
                        'session': current}, False
            if inbox_event_digest is not None:
                _require(_digest(inbox_event_digest), 'invalid_inbox_reference')
                cur.execute('SELECT event_ref FROM nexus_v7_test.v8_session_events '
                    'WHERE session_id=%s AND inbox_event_digest=%s', (session_id, inbox_event_digest))
                if cur.fetchone() is not None:
                    return {'status': 'CONFLICT', 'session': current}, False
            if current['revision'] != expected_revision:
                return {'status': 'CONFLICT', 'session': current}, False
            old_phase, old_state = current['phase'], current['state']
            _require(phase == old_phase or phase in _NEXT[old_phase], 'phase_transition_denied')
            _require(phase not in ('BOOKING', 'BOOKED') or phase == old_phase, 'booking_claim_api_required')
            at = self._now(cur)
            if at >= _time(current['expires_at']):
                _require(phase in ('EXPIRED', 'HOLD', 'BOOKED'), 'session_expired')
            is_new_offer = phase == 'OFFERED' and old_phase == 'NEEDS_OFFER'
            _require(generation == current['generation'] + (1 if is_new_offer else 0), 'generation_transition_denied')
            is_renewal = phase == 'NEEDS_OFFER' and old_phase != 'NEEDS_OFFER'
            if is_renewal:
                proof = state.get('renewal_event_digest')
                _require(_digest(proof) and proof == inbox_event_digest
                    and proof not in [old_state.get(k) for k in ('selection_event_digest',
                        'confirmation_event_digest', 'professional_event_digest', 'renewal_event_digest')],
                    'authenticated_renewal_required')
            proof_transitions = {
                'selection_event_digest': phase == 'SELECTED' and old_phase in ('OFFERED', 'SELECTED'),
                'confirmation_event_digest': (old_phase, phase) in (('SELECTED', 'AWAITING_PROFESSIONAL'),
                                                                    ('SELECTED', 'APPROVED')),
                'professional_event_digest': (old_phase, phase) in (('AWAITING_PROFESSIONAL', 'APPROVED'),
                                                                    ('SELECTED', 'APPROVED')),
            }
            for field in proof_transitions:
                if state[field] is not None and state[field] != old_state[field]:
                    direct = (field == 'professional_event_digest' and (old_phase, phase) == ('SELECTED', 'APPROVED')
                              and state[field] == hashlib.sha256(b'v8-direct-booking\0'
                                  + state['confirmation_event_digest'].encode()).hexdigest()
                              and os.environ.get('NEXUS_V8_MULTI_PATIENT') == 'YES')
                    _require(proof_transitions[field] and (direct or state[field] == inbox_event_digest),
                             'inbox_evidence_required')
                elif state[field] != old_state[field]:
                    _require(is_new_offer, 'prior_evidence_is_immutable')
            if is_new_offer:
                _require(all(state[k] is None for k in ('selected_slot', 'selection_event_digest',
                    'confirmation_event_digest', 'professional_event_digest', 'professional_expires_at', 'booking')),
                    'renewal_must_clear_prior_selection')
                _require(at < _time(state['offer_expires_at']) <= _time(current['expires_at']), 'offer_deadline_invalid')
                _require(all(_time(o['start']) > at + timedelta(minutes=5) for o in state['options']), 'slot_not_future')
            elif ((phase in ('SELECTED', 'AWAITING_PROFESSIONAL') and phase != old_phase)
                  or (old_phase, phase) == ('SELECTED', 'APPROVED') or (
                    phase == old_phase == 'SELECTED' and state['selected_slot'] != old_state['selected_slot'])):
                _require(at < _time(old_state['offer_expires_at']), 'patient_offer_expired')
            if not is_new_offer:
                _require(state['options'] == old_state['options']
                         and state['offer_expires_at'] == old_state['offer_expires_at'], 'offer_snapshot_is_immutable')
            if old_phase in ('AWAITING_PROFESSIONAL', 'APPROVED', 'BOOKING', 'BOOKED') and phase not in ('NEEDS_REOFFER', 'HOLD', 'EXPIRED'):
                for field in ('selected_slot', 'selection_event_digest', 'confirmation_event_digest', 'professional_expires_at'):
                    _require(state[field] == old_state[field], 'confirmed_request_is_immutable')
            if old_phase == 'SELECTED' and phase in ('AWAITING_PROFESSIONAL', 'APPROVED'):
                _require(state['selected_slot'] == old_state['selected_slot']
                         and state['selection_event_digest'] == old_state['selection_event_digest'], 'selection_changed_at_confirmation')
                _require(at < _time(state['professional_expires_at']), 'professional_deadline_invalid')
            if old_phase == 'APPROVED' and phase not in ('NEEDS_REOFFER', 'HOLD', 'EXPIRED'):
                _require(state['professional_event_digest'] == old_state['professional_event_digest'], 'professional_proof_is_immutable')
            if phase in ('APPROVED',) and phase != old_phase:
                _require(at < _time(state['professional_expires_at']), 'professional_request_expired')
            if state['professional_expires_at'] is not None:
                _require(_time(state['professional_expires_at']) <= _time(current['expires_at']), 'professional_deadline_invalid')
                if state['selected_slot'] is not None:
                    selected = next(o for o in state['options'] if o['slot_id'] == state['selected_slot'])
                    _require(_time(state['professional_expires_at']) <= _time(selected['start']) - timedelta(minutes=5),
                             'professional_deadline_after_slot_cutoff')
            last = state.get('last_user_at')
            if last is not None:
                _require(_time(last) <= at + timedelta(seconds=30)
                    and (old_state.get('last_user_at') is None or _time(last) >= _time(old_state['last_user_at'])),
                    'user_timestamp_invalid')
            elif old_state.get('last_user_at') is not None:
                raise _Denied('user_timestamp_cannot_be_erased')
            cur.execute('SELECT status FROM nexus_v7_test.v8_session_booking_claims WHERE session_id=%s', (session_id,))
            claim = cur.fetchone()
            if claim is not None:
                _require(phase in ('BOOKING', 'BOOKED', 'HOLD') and state['booking'] == old_state['booking'],
                         'booking_claim_cannot_be_rewound')
                for field in ('options', 'selected_slot', 'selection_event_digest', 'confirmation_event_digest',
                              'professional_event_digest', 'professional_expires_at'):
                    _require(state[field] == old_state[field], 'booking_proof_is_immutable')
            else:
                _require(state['booking'] is None, 'booking_claim_api_required')
            if release_change_id is not None:
                from .v8_slot_waitlist import reserve_offer
                _require(is_new_offer and event_kind=='FRESH_OFFER'
                         and state.get('waitlist_change_id')==release_change_id
                         and inbox_event_digest is None, 'waitlist_transition_required')
                if not reserve_offer(cur,current,state,generation,release_change_id):
                    return {'status':'CONFLICT','session':current},False
            changed_state = (phase, generation, state) != (old_phase, current['generation'], old_state)
            next_revision = expected_revision + int(changed_state)
            if changed_state:
                cur.execute('UPDATE nexus_v7_test.v8_session_sessions SET phase=%s,generation=%s,revision=%s,'
                    'state_json=%s::jsonb,updated_at=clock_timestamp() WHERE session_id=%s AND revision=%s',
                    (phase, generation, next_revision, _json(state), session_id, expected_revision))
                _require(cur.rowcount == 1, 'revision_conflict')
            self._event(cur, session_id, event_ref, event_kind, expected_revision, next_revision,
                dict(request_sha256=fingerprint, from_phase=old_phase, phase=phase, generation=generation,
                     state=state), inbox_event_digest)
            return {'status': 'COMMITTED', 'session': self._session(cur, session_id)}, True
        return self._write(action)

    def list_messages(self, session_id, *, with_presentation=False):
        """Read legacy receipts, or explicitly include owner-only attestations.

        The receiver retains its original outbox read capability. Presentation
        history is a separate owner read and never falls back when unavailable.
        Effect and evidence callers must request it explicitly.
        """
        def read(cur):
            _require(_ref(session_id) and type(with_presentation) is bool)
            cur.execute('SELECT ' + _OUTBOX_COLUMNS + ' FROM nexus_v7_test.v8_session_outbox '
                        'WHERE session_id=%s ORDER BY created_at,message_key', (session_id,))
            messages = [_message_row(r) for r in cur.fetchall()]
            return (_presentations_for_messages(cur, session_id, messages)
                    if with_presentation else messages)
        return self._read(read)

    @staticmethod
    def _message(cur, session_id, message_key, locked=False):
        cur.execute('SELECT ' + _OUTBOX_COLUMNS + ' FROM nexus_v7_test.v8_session_outbox '
            'WHERE session_id=%s AND message_key=%s' + (' FOR UPDATE' if locked else ''), (session_id, message_key))
        message = _message_row(cur.fetchone())
        if message is not None:
            _presentations_for_messages(cur, session_id, [message])
        return message

    def plan_message(self, session_id, *, message_key, payload, actions,
                     expected_revision=None, expires_at=None, presentation=None, presentation_hmac=None):
        def action(cur):
            _require(_ref(message_key) and type(payload) is dict and type(actions) is list and len(actions) <= 10)
            _json(payload, 32768); _json(actions, 32768)
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            if expected_revision is not None and expected_revision != session['revision']:
                return {'status': 'CONFLICT'}, False
            _require(payload.get('messaging_product') == 'whatsapp'
                and payload.get('to') in (session['patient_sender'], session['professional_sender']), 'recipient_mismatch')
            for item in actions:
                _require(type(item) is dict and item.get('session_id') == session_id
                    and item.get('clinic_id') == session['clinic_id'] and item.get('sender_digest') == session['sender_digest']
                    and item.get('generation') == session['generation'] and item.get('binding_hash') == session['binding_hash']
                    and item.get('role') in ('PATIENT', 'PROFESSIONAL_TEST'), 'action_binding_mismatch')
                _require(_time(item['expires_at']) <= _time(session['expires_at']), 'action_deadline_invalid')
            deadline = _time(expires_at) if expires_at is not None else None
            intent = dict(payload=payload, actions=actions, expires_at=expires_at)
            if presentation is not None or presentation_hmac is not None:
                _require(type(presentation) is dict and _digest(presentation_hmac)
                         and validate_presentation(presentation) == presentation,
                         'presentation_intent_invalid')
                intent.update(presentation=presentation, presentation_hmac=presentation_hmac)
            fingerprint = _hash(intent)
            current = self._message(cur, session_id, message_key)
            if current:
                return {'status': 'ALREADY_PLANNED' if current['payload_sha256'] == fingerprint else 'CONFLICT',
                        'message': current}, False
            cur.execute('INSERT INTO nexus_v7_test.v8_session_outbox '
                '(session_id,message_key,session_revision,generation,phase,context_sha256,payload_json,actions_json,'
                'payload_sha256,expires_at) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s)',
                (session_id, message_key, session['revision'], session['generation'], session['phase'],
                 _context(session, message_key), _json(payload), _json(actions), fingerprint, deadline))
            if presentation is not None:
                self._event(cur, session_id, presentation_event_ref(message_key), 'MESSAGE_PRESENTATION',
                    session['revision'], session['revision'], dict(message_key=message_key,
                        presentation=presentation, presentation_hmac=presentation_hmac))
            return {'status': 'PLANNED', 'message': self._message(cur, session_id, message_key)}, True
        return self._write(action)

    def claim_message(self, session_id, message_key):
        def action(cur):
            _require(_ref(message_key))
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            message = self._message(cur, session_id, message_key, True)
            _require(message is not None, 'message_unavailable')
            if message['state'] != 'PLANNED':
                return {'status': 'ALREADY_CLAIMED', 'message': message}, False
            at = self._now(cur)
            _require(session['last_user_at'] is not None
                and at < _time(session['last_user_at']) + timedelta(hours=24), 'whatsapp_window_unverified')
            _require(message['context_sha256'] == _context(session, message_key), 'message_context_replaced')
            if message['expires_at'] is not None:
                _require(at < _time(message['expires_at']), 'message_expired')
            if at >= _time(session['expires_at']):
                _require(not message['actions'] and session['phase'] in ('EXPIRED', 'BOOKED', 'HOLD'), 'session_expired')
            for item in message['actions']:
                _require(at < _time(item['expires_at']), 'action_expired')
            cur.execute("UPDATE nexus_v7_test.v8_session_outbox SET state='ATTEMPTED',attempted_at=clock_timestamp() "
                        "WHERE session_id=%s AND message_key=%s AND state='PLANNED'", (session_id, message_key))
            _require(cur.rowcount == 1, 'message_claim_conflict')
            return {'status': 'CLAIMED', 'message': self._message(cur, session_id, message_key)}, True
        return self._write(action)

    def record_send(self, session_id, message_key, *, outcome, provider_id=None):
        def action(cur):
            result = outcome.upper() if type(outcome) is str else None
            _require(result in ('ACCEPTED', 'REJECTED', 'UNKNOWN'), 'invalid_send_outcome')
            _require((result == 'ACCEPTED' and type(provider_id) is str and _WAMID.fullmatch(provider_id) is not None)
                or (result != 'ACCEPTED' and provider_id is None), 'invalid_provider_receipt')
            message = self._message(cur, session_id, message_key, True)
            _require(message is not None, 'message_unavailable')
            if message['state'] != 'ATTEMPTED':
                exact = message['state'] == result and message['provider_id'] == provider_id
                return {'status': 'ALREADY_RECORDED' if exact else 'CONFLICT', 'message': message}, False
            cur.execute('UPDATE nexus_v7_test.v8_session_outbox SET state=%s,provider_id=%s,'
                'completed_at=clock_timestamp() WHERE session_id=%s AND message_key=%s AND state=\'ATTEMPTED\'',
                (result, provider_id, session_id, message_key))
            return {'status': 'RECORDED', 'message': self._message(cur, session_id, message_key)}, True
        return self._write(action)

    @staticmethod
    def _booking(cur, session_id):
        cur.execute('SELECT run_id,operation_ref,status,event_id,verified_at,generation,approval_sha256,claimed_at '
                    'FROM nexus_v7_test.v8_session_booking_claims WHERE session_id=%s', (session_id,))
        row = cur.fetchone()
        if row is None:
            return None
        return dict(run_id=row[0], operation_ref=row[1], status=row[2], event_id=row[3],
            verified_at=_iso(row[4]), generation=row[5], approval_sha256=row[6], claimed_at=_iso(row[7]))

    def claim_booking_once(self, session_id, *, expected_revision, booking_run_id, operation_ref, event_ref):
        def action(cur):
            _require(type(expected_revision) is int and type(booking_run_id) is str
                     and _BOOKING_RUN.fullmatch(booking_run_id) is not None and _ref(operation_ref))
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            existing = self._booking(cur, session_id)
            if existing:
                return {'status': 'ALREADY_CLAIMED', 'session': session, 'claim': existing}, False
            if expected_revision != session['revision']:
                return {'status': 'CONFLICT', 'session': session}, False
            _require(session['phase'] == 'APPROVED', 'professional_approval_required')
            _validate_state(session['state'], 'APPROVED')
            at = self._now(cur)
            _require(at < _time(session['expires_at']) and at < _time(session['state']['professional_expires_at']),
                     'booking_authority_expired')
            selected = next(o for o in session['state']['options'] if o['slot_id'] == session['state']['selected_slot'])
            _require(at + timedelta(minutes=5) < _time(selected['start']), 'selected_slot_too_close')
            cur.execute("SELECT config_json FROM nexus_v7_test.v8_session_epochs WHERE session_id=%s "
                        "AND purpose='BOOKING' AND phase='CLAIMED' FOR UPDATE", (session_id,))
            epochs = cur.fetchall()
            _require(len(epochs) == 1 and epochs[0][0].get('run_id') == booking_run_id
                and epochs[0][0].get('operation_ref') == operation_ref
                and epochs[0][0].get('session_binding_hash') == session['binding_hash']
                and epochs[0][0].get('selected_slot') == selected, 'booking_epoch_binding_required')
            proof = _hash(dict(binding_hash=session['binding_hash'], generation=session['generation'], state=session['state']))
            cur.execute('INSERT INTO nexus_v7_test.v8_session_booking_claims '
                '(session_id,run_id,operation_ref,generation,approval_sha256,status) VALUES(%s,%s,%s,%s,%s,\'CLAIMED\')',
                (session_id, booking_run_id, operation_ref, session['generation'], proof))
            claim = self._booking(cur, session_id)
            state = dict(session['state'])
            state['booking'] = {key: claim[key] for key in ('status', 'run_id', 'operation_ref', 'event_id', 'verified_at')}
            cur.execute("UPDATE nexus_v7_test.v8_session_sessions SET phase='BOOKING',revision=revision+1,"
                'state_json=%s::jsonb,updated_at=clock_timestamp() WHERE session_id=%s', (_json(state), session_id))
            self._event(cur, session_id, event_ref, 'BOOKING_CLAIMED', expected_revision, expected_revision + 1,
                        dict(claim=claim))
            return {'status': 'CLAIMED', 'session': self._session(cur, session_id), 'claim': claim}, True
        return self._write(action)

    def finish_booking_once(self, session_id, *, outcome, provider_id=None, event_ref):
        def action(cur):
            result = outcome.upper() if type(outcome) is str else None
            if result == 'PENDING_RECONCILIATION':
                result = 'UNKNOWN'
            _require(result in ('CONFIRMED', 'REJECTED', 'UNKNOWN'), 'invalid_booking_outcome')
            _require((result == 'CONFIRMED' and type(provider_id) is str
                      and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,255}', provider_id) is not None)
                     or (result != 'CONFIRMED' and provider_id is None), 'invalid_booking_receipt')
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            claim = self._booking(cur, session_id)
            _require(claim is not None, 'booking_claim_required')
            if claim['status'] != 'CLAIMED':
                exact = claim['status'] == result and claim['event_id'] == provider_id
                return {'status': 'ALREADY_RECORDED' if exact else 'CONFLICT', 'session': session, 'claim': claim}, False
            cur.execute('UPDATE nexus_v7_test.v8_session_booking_claims SET status=%s,event_id=%s,'
                'verified_at=CASE WHEN %s=\'CONFIRMED\' THEN clock_timestamp() ELSE NULL END WHERE session_id=%s',
                (result, provider_id, result, session_id))
            claim = self._booking(cur, session_id)
            state = dict(session['state'])
            state['booking'] = {key: claim[key] for key in ('status', 'run_id', 'operation_ref', 'event_id', 'verified_at')}
            phase = 'BOOKED' if result == 'CONFIRMED' else 'HOLD'
            cur.execute('UPDATE nexus_v7_test.v8_session_sessions SET phase=%s,revision=revision+1,'
                'state_json=%s::jsonb,updated_at=clock_timestamp() WHERE session_id=%s', (phase, _json(state), session_id))
            self._event(cur, session_id, event_ref, 'BOOKING_RESULT', session['revision'], session['revision'] + 1,
                        dict(claim=claim))
            return {'status': 'RECORDED', 'session': self._session(cur, session_id), 'claim': claim}, True
        return self._write(action)

    def list_epochs(self, session_id):
        def read(cur):
            cur.execute('SELECT ' + _EPOCH_COLUMNS + ' FROM nexus_v7_test.v8_session_epochs '
                        'WHERE session_id=%s ORDER BY created_at,epoch_id', (session_id,))
            return [_epoch_row(r) for r in cur.fetchall()]
        return self._read(read)

    @staticmethod
    def _epoch(cur, session_id, epoch_id):
        cur.execute('SELECT ' + _EPOCH_COLUMNS + ' FROM nexus_v7_test.v8_session_epochs '
                    'WHERE session_id=%s AND epoch_id=%s FOR UPDATE', (session_id, epoch_id))
        return _epoch_row(cur.fetchone())

    def claim_epoch(self, session_id, *, epoch_id, purpose, config):
        def action(cur):
            _require(_ref(epoch_id) and purpose in ('AVAILABILITY', 'BOOKING', 'REFRESH') and type(config) is dict)
            _json(config); _no_credentials(config)
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            existing = self._epoch(cur, session_id, epoch_id)
            if existing:
                exact = existing['purpose'] == purpose and existing['config'] == config
                return {'status': 'ALREADY_CLAIMED' if exact else 'CONFLICT', 'epoch': existing}, False
            _require(self._now(cur) < _time(session['expires_at'])
                and session['phase'] not in ('EXPIRED', 'HOLD', 'BOOKED'), 'session_not_operational')
            cur.execute('SELECT phase,outcome_json FROM nexus_v7_test.v8_session_epochs WHERE session_id=%s', (session_id,))
            _require(all(r[0] == 'CLOSED' and not _uncertain(r[1]) for r in cur.fetchall()), 'previous_epoch_requires_review')
            cur.execute('INSERT INTO nexus_v7_test.v8_session_epochs '
                '(session_id,epoch_id,purpose,phase,config_json) VALUES(%s,%s,%s,\'CLAIMED\',%s::jsonb)',
                (session_id, epoch_id, purpose, _json(config)))
            self._event(cur, session_id, 'epoch-claim:' + epoch_id, 'EPOCH_CLAIMED',
                session['revision'], session['revision'], dict(epoch_id=epoch_id, purpose=purpose, config=config))
            return {'status': 'CLAIMED', 'epoch': self._epoch(cur, session_id, epoch_id)}, True
        return self._write(action)

    def record_epoch(self, session_id, epoch_id, *, phase, policy_revision=None, outcome=None):
        def action(cur):
            _require(phase in _EPOCH_NEXT and (policy_revision is None or type(policy_revision) is int and policy_revision > 0))
            _json(outcome); _no_credentials(outcome)
            session = self._session(cur, session_id, locked=True)
            _require(session is not None, 'session_unavailable')
            epoch = self._epoch(cur, session_id, epoch_id)
            _require(epoch is not None, 'epoch_claim_required')
            if phase == epoch['phase']:
                exact = (policy_revision is None or policy_revision == epoch['policy_revision']) and (
                    outcome is None or outcome == epoch['outcome'])
                return {'status': 'ALREADY_RECORDED' if exact else 'CONFLICT', 'epoch': epoch}, False
            allowed = set(_EPOCH_NEXT[epoch['phase']])
            if epoch['phase'] != 'CLOSED':
                allowed.update(('HOLD', 'STOP_ATTEMPTED'))
            _require(phase in allowed, 'epoch_phase_transition_denied')
            _require(epoch['policy_revision'] is None or policy_revision is None
                or policy_revision == epoch['policy_revision'], 'epoch_receipt_changed')
            effective_outcome = outcome if outcome is not None else epoch['outcome']
            if _uncertain(epoch['outcome']) and outcome is not None and outcome != epoch['outcome']:
                effective_outcome = dict(prior=epoch['outcome'], cleanup=outcome)
            cur.execute('UPDATE nexus_v7_test.v8_session_epochs SET phase=%s,policy_revision=coalesce(%s,policy_revision),'
                'outcome_json=%s::jsonb,updated_at=clock_timestamp() WHERE session_id=%s AND epoch_id=%s',
                (phase, policy_revision, _json(effective_outcome), session_id, epoch_id))
            ref = 'epoch-result:' + hashlib.sha256(_json(dict(epoch_id=epoch_id, phase=phase,
                policy_revision=policy_revision, outcome=outcome)).encode('ascii')).hexdigest()
            self._event(cur, session_id, ref, 'EPOCH_RECORDED', session['revision'], session['revision'],
                dict(epoch_id=epoch_id, from_phase=epoch['phase'], phase=phase, policy_revision=policy_revision, outcome=outcome))
            return {'status': 'RECORDED', 'epoch': self._epoch(cur, session_id, epoch_id)}, True
        return self._write(action)
