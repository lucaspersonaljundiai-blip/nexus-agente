"""Bounded owner-only renewal of the actual isolated V6 policy's expiry.

This is not an authorization issuer. ``prepare_renewal`` is read-only and does
not approve its output. An independently authenticated administrator records a
new explicit human grant and a separate exact technical plan review in the
owner-only tables. The technical reviewer may be an agent acting under that
authorized owner boundary; its review must never be presented as a second
human approval. References/hashes are evidence locators, not proof by themselves.
``apply_renewal`` requires that protected record, current owner custody and a
dedicated opt-in; the worker, webhook and normal enrollment path never call it.

Only valid_until changes. The existing revision trigger runs, and an immutable
renewal receipt commits atomically. Policy ciphertext, prior consent metadata,
credential references, all OAuth tokens and every effect flag stay unchanged.
No module import, CLI execution, planning or reconciliation performs provider
I/O or issues a grant. Unknown commit outcomes require explicit read-only
reconciliation; this module contains no retry loop and no grant/review writer.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re

from .v6_private_credential_preflight import configuration
from .v6_write_enrollment_policy_once import FIELDS, REFERENCE
from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
from nexus_integrado.nexus_adaptacao.google_write_storage_profile import storage_profile


WORKER = 'srv-dbrclc56e07s73b94ceg'
DATABASE = 'nexus_whatsapp_inbox_teste'
OWNER = 'nexus_inbox_teste'
CLINIC = 'nexus-piloto'
CALENDAR = '8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com'
PATIENT, PHONE = '5511995814886', '1368227223044885'
PURPOSE = 'new-solo-functional-test'
SCHEMA = 'nexus_v8_policy_renewal'
POLICY = 'nexus_v6_google_write_policy_v1.policies'
OPT_IN = 'NEXUS_V8_POLICY_RENEWAL_OWNER_ENABLED'
MAX_DURATION = timedelta(days=365)   # owner-approved long window, only for this isolated fictitious test calendar
PLAN_LIFETIME = timedelta(minutes=10)
_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}\Z')
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_COLUMNS = ('revision,valid_until,write_enrollment_authorized,clinic_write_consented,'
            'create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,'
            'paused,revoked,key_id,nonce,ciphertext')
_CLOSED_FLAGS = (True, True, False, False, False, False, False, False)
_PLAN_KEYS = frozenset(('version', 'request_ref', 'requested_at', 'purpose', 'request_evidence_sha256',
    'binding_hash', 'config_sha256', 'expected_revision', 'old_valid_until', 'envelope_sha256',
    'new_valid_until', 'prepared_at'))
_BASE_TABLES = (POLICY, SCHEMA+'.admin_grants', SCHEMA+'.plan_reviews', SCHEMA+'.renewals',
    'nexus_v6_google_write_oauth_v1.credential_locks', 'nexus_v6_google_write_oauth_v1.intents',
    'nexus_v6_test.runs', 'nexus_v6_test.leases', 'nexus_v6_test.bookings',
    'nexus_v6_test.outbound_attempts', 'nexus_v7_test.outbox', 'nexus_v7_test.media_assets',
    'nexus_v7_test.v8_session_sessions', 'nexus_v7_test.v8_session_epochs',
    'nexus_v7_test.v8_session_outbox', 'nexus_v7_test.v8_session_booking_claims')


class RenewalDenied(PermissionError):
    """Fixed categorical reason, never raw DB, configuration or provider data."""


def _require(value, code='RENEWAL_PRECONDITION_FAILED'):
    if not value:
        raise RenewalDenied(code)


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    _require(isinstance(value, datetime) and value.utcoffset() is not None, 'INVALID_TIME')
    return value.astimezone(timezone.utc)


def _iso(value):
    return _time(value).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _sha(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class RenewalRequest:
    """Unapproved request description; constructing it confers no authority."""
    request_ref: str
    requested_at: datetime
    valid_until: datetime
    request_evidence_sha256: str
    purpose: str = PURPOSE

    def checked(self, now):
        _require(type(self.request_ref) is str and _REF.fullmatch(self.request_ref)
                 and self.request_ref != REFERENCE, 'NEW_REQUEST_REFERENCE_REQUIRED')
        _require(self.purpose == PURPOSE and type(self.request_evidence_sha256) is str
                 and _HEX.fullmatch(self.request_evidence_sha256), 'EXPLICIT_NEW_REQUEST_REQUIRED')
        start, end, at = _time(self.requested_at), _time(self.valid_until), _time(now)
        _require(start <= at < end <= start + MAX_DURATION and end <= at + MAX_DURATION,
                 'REQUEST_WINDOW_INVALID')
        return start, end


@dataclass(frozen=True, repr=False)
class _ProtectedContext:
    fields: dict
    locator: bytes
    config_sha256: str
    credential_ref: str
    cipher: object
    domain: str


def _context(env):
    _require(env.get('RENDER_SERVICE_ID') == WORKER
             and env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED') == 'YES', 'EXACT_PRIVATE_WORKER_REQUIRED')
    binding, (key, index) = configuration(env)
    _require(binding['clinic_id'] == CLINIC and binding['calendar_id'] == CALENDAR,
             'EXACT_SOLO_BINDING_REQUIRED')
    fields = {k: binding[k] for k in FIELDS}
    profile = storage_profile('v6-isolated-v1')
    locator = _digest(index, profile.domain('google-write-policy-binding-v1'), list(fields.values()))
    credential_binding = _digest(index, profile.domain('write-credential-binding-v1'),
                                 [fields[k] for k in FIELDS[:4]])
    enrollment = _digest(index, profile.domain('write-enrollment-metadata-v1'), [binding['enrollment_reference']])
    credential_ref = _digest(index, profile.domain('write-credential-reference-v1'),
                              [credential_binding.hex(), enrollment.hex()]).hex()
    config_digest = _sha(dict(profile=profile.name, worker=WORKER, binding=binding,
                             patient=PATIENT, phone=PHONE, calendar_summary='NEXUS — Testes'))
    return _ProtectedContext(fields, locator, config_digest, credential_ref,
        EnvelopeCipher(_KeyProvider(key)), profile.domain('google-write-policy-v1'))


def _owner_identity(cur):
    cur.execute('SELECT current_database(),current_user,session_user')
    _require(cur.fetchone() == (DATABASE, OWNER, OWNER), 'OWNER_CAPABILITY_REQUIRED')


def _database_now(cur):
    cur.execute('SELECT clock_timestamp()')
    row = cur.fetchone()
    _require(row is not None and len(row) == 1, 'DATABASE_CLOCK_REQUIRED')
    return _time(row[0])


def _snapshot(cur, context, *, lock=False):
    cur.execute('SELECT '+_COLUMNS+' FROM '+POLICY+' WHERE binding_hash=%s'+(' FOR UPDATE' if lock else ''),
                (context.locator,))
    row = cur.fetchone()
    _require(row is not None and len(row) == 13, 'POLICY_UNAVAILABLE')
    revision, until = row[:2]
    _require(type(revision) is int and 0 < revision <= 9223372036854775807, 'POLICY_REVISION_INVALID')
    _require(all(type(v) is bool for v in row[2:10]) and tuple(row[2:10]) == _CLOSED_FLAGS,
             'POLICY_NOT_CLOSED_AND_CONSENTED')
    key_id, nonce, ciphertext = row[10], bytes(row[11]), bytes(row[12])
    _require(type(key_id) is str and len(nonce) == 12 and 0 < len(ciphertext) <= 16400,
             'POLICY_ENVELOPE_INVALID')
    envelope = (key_id, nonce, ciphertext)
    raw = context.cipher.open(context.domain, context.locator, envelope)
    _require(type(raw) is bytes and len(raw) <= 16384, 'POLICY_PAYLOAD_INVALID')
    data = json.loads(raw, object_pairs_hook=_unique_object)
    _require(type(data) is dict and set(data) == set(FIELDS)|{'policy_ref','consent_ref','credential_ref'},
             'POLICY_BINDING_MISMATCH')
    _require(all(data[k] == context.fields[k] for k in FIELDS)
             and data['policy_ref'] == REFERENCE and data['consent_ref'] == REFERENCE
             and data['credential_ref'] == context.credential_ref, 'POLICY_BINDING_MISMATCH')
    return dict(revision=revision, valid_until=_time(until), envelope=envelope,
                envelope_sha256=_sha([key_id, nonce.hex(), ciphertext.hex()]))


def build_plan(snapshot, request, *, binding_hash, config_sha256, database_now,
               expected_revision, expected_valid_until):
    """Pure deterministic construction. Input must come from protected preflight.

    The resulting hash is not a grant, capability, signature or human approval.
    Apply always reloads and authenticates the original encrypted policy itself.
    """
    _require(type(request) is RenewalRequest, 'EXPLICIT_NEW_REQUEST_REQUIRED')
    now = _time(database_now)
    start, end = request.checked(now)
    _require(type(expected_revision) is int and expected_revision > 0
             and snapshot['revision'] == expected_revision
             and snapshot['valid_until'] == _time(expected_valid_until), 'EXPECTED_POLICY_CHANGED')
    _require(snapshot['valid_until'] < start <= now, 'NEW_REQUEST_AFTER_EXPIRY_REQUIRED')
    for value in (binding_hash, config_sha256, snapshot['envelope_sha256']):
        _require(type(value) is str and _HEX.fullmatch(value), 'INVALID_PROTECTED_DIGEST')
    return dict(version=1, request_ref=request.request_ref, requested_at=_iso(start), purpose=request.purpose,
        request_evidence_sha256=request.request_evidence_sha256, binding_hash=binding_hash,
        config_sha256=config_sha256, expected_revision=expected_revision,
        old_valid_until=_iso(snapshot['valid_until']), envelope_sha256=snapshot['envelope_sha256'],
        new_valid_until=_iso(end), prepared_at=_iso(now))


def plan_sha256(plan):
    _validate_plan(plan)
    return _sha(plan)


def _validate_plan(plan):
    _require(type(plan) is dict and set(plan) == _PLAN_KEYS
             and type(plan['version']) is int and plan['version'] == 1, 'INVALID_PLAN')
    for name in ('binding_hash','config_sha256','request_evidence_sha256','envelope_sha256'):
        _require(type(plan[name]) is str and _HEX.fullmatch(plan[name]), 'INVALID_PLAN')
    for name in ('requested_at','old_valid_until','new_valid_until','prepared_at'):
        _require(type(plan[name]) is str and plan[name] == _iso(plan[name]), 'INVALID_PLAN')
    request = RenewalRequest(plan['request_ref'], _time(plan['requested_at']),
        _time(plan['new_valid_until']), plan['request_evidence_sha256'], plan['purpose'])
    request.checked(_time(plan['prepared_at']))
    _require(type(plan['expected_revision']) is int and plan['expected_revision'] > 0
             and _time(plan['old_valid_until']) < _time(plan['requested_at']), 'INVALID_PLAN')
    return request


def _optional_tables(cur):
    names = ('nexus_v6_test.media_attempts', 'nexus_v7_test.v8_intake_states',
             'nexus_v7_test.v8_intake_inbox', 'nexus_v7_test.v8_intake_events', 'nexus_v7_test.v8_intake_outbox')
    present = []
    for name in names:
        cur.execute('SELECT to_regclass(%s) IS NOT NULL', (name,))
        result = cur.fetchone()
        _require(result in ((True,), (False,)), 'SCHEMA_INSPECTION_FAILED')
        if result == (True,):
            present.append(name)
    intake = [n for n in present if 'v8_intake_' in n]
    _require(len(intake) in (0, 4), 'PARTIAL_INTAKE_SCHEMA')
    return present


def _effects_closed(cur, context, optional):
    b = context.fields
    cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE clinic_id=%s AND calendar_id=%s "
        "AND (fence_state<>'CLOSED' OR relay_enabled)),"
        "EXISTS(SELECT 1 FROM nexus_v6_test.leases l JOIN nexus_v6_test.runs r USING(run_id) "
        "WHERE r.clinic_id=%s AND r.calendar_id=%s AND l.state='ACTIVE'),"
        "EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s "
        "AND state<>'CONFIRMED'),"
        "EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts a JOIN nexus_v6_test.runs r USING(run_id) "
        "WHERE r.clinic_id=%s AND r.calendar_id=%s AND a.state IN ('ATTEMPTED','UNKNOWN')),"
        "EXISTS(SELECT 1 FROM nexus_v7_test.outbox a JOIN nexus_v6_test.runs r USING(run_id) "
        "WHERE r.clinic_id=%s AND r.calendar_id=%s AND a.state IN ('ATTEMPTED','UNKNOWN'))",
        (b['clinic_id'], b['calendar_id'])*5)
    _require(cur.fetchone() == (False,)*5, 'ACTIVE_OR_UNCERTAIN_V6_EFFECT')
    cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_epochs e "
        "JOIN nexus_v7_test.v8_session_sessions s USING(session_id) "
        "WHERE s.clinic_id=%s AND s.calendar_id=%s AND e.phase<>'CLOSED'),"
        "EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_outbox o "
        "JOIN nexus_v7_test.v8_session_sessions s USING(session_id) "
        "WHERE s.clinic_id=%s AND s.calendar_id=%s AND o.state IN ('ATTEMPTED','UNKNOWN')),"
        "EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_booking_claims c "
        "JOIN nexus_v7_test.v8_session_sessions s USING(session_id) "
        "WHERE s.clinic_id=%s AND s.calendar_id=%s AND c.status IN ('CLAIMED','UNKNOWN'))",
        (b['clinic_id'], b['calendar_id'])*3)
    _require(cur.fetchone() == (False,)*3, 'ACTIVE_OR_UNCERTAIN_V8_EFFECT')
    # Enrollment lock/intent metadata only: no token table or encrypted token is read.
    cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v6_google_write_oauth_v1.credential_locks),'
        'EXISTS(SELECT 1 FROM nexus_v6_google_write_oauth_v1.intents),'
        "EXISTS(SELECT 1 FROM nexus_v7_test.media_assets WHERE state IN ('ATTEMPTED','UNKNOWN'))")
    _require(cur.fetchone() == (False,)*3, 'ENROLLMENT_OR_MEDIA_UNCERTAIN')
    if 'nexus_v6_test.media_attempts' in optional:
        cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts a "
            "JOIN nexus_v6_test.runs r USING(run_id) WHERE r.clinic_id=%s AND r.calendar_id=%s "
            "AND a.state IN ('ATTEMPTED','UNKNOWN'))", (b['clinic_id'], b['calendar_id']))
        _require(cur.fetchone() == (False,), 'MEDIA_UNCERTAIN')
    if 'nexus_v7_test.v8_intake_states' in optional:
        cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_outbox o "
            "JOIN nexus_v7_test.v8_intake_states s USING(intake_id) "
            "WHERE s.clinic_id=%s AND s.calendar_id=%s AND o.state IN ('ATTEMPTED','UNKNOWN'))",
            (b['clinic_id'], b['calendar_id']))
        _require(cur.fetchone() == (False,), 'INTAKE_MESSAGE_UNCERTAIN')


def _custody(cur):
    """The protected owner, no PUBLIC/runtime writers, and enabled audit triggers."""
    for table in (POLICY, SCHEMA+'.admin_grants', SCHEMA+'.plan_reviews', SCHEMA+'.renewals'):
        cur.execute("SELECT pg_get_userbyid(c.relowner)=current_user,"
            "NOT has_table_privilege('nexus_v6_runtime',c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER'),"
            "NOT EXISTS(SELECT 1 FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a "
            "WHERE a.grantee=0 AND a.privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER')) "
            "FROM pg_class c WHERE c.oid=%s::regclass", (table,))
        _require(cur.fetchone() == (True, True, True), 'PROTECTED_ADMIN_CUSTODY_REQUIRED')
    for table, names in ((POLICY, ('policy_revision',)),
                         (SCHEMA+'.admin_grants', ('grant_administrator','grants_immutable')),
                         (SCHEMA+'.plan_reviews', ('review_administrator','reviews_immutable')),
                         (SCHEMA+'.renewals', ('renewal_administrator','renewals_immutable'))):
        cur.execute("SELECT tgname FROM pg_trigger WHERE tgrelid=%s::regclass "
                    "AND NOT tgisinternal AND tgenabled IN ('O','A') ORDER BY tgname", (table,))
        _require(set(names).issubset({row[0] for row in cur.fetchall()}), 'PROTECTED_TRIGGERS_REQUIRED')


def _lock_quiescent_scope(cur, context, optional):
    # Nonblocking locks: refusal is safe; no provider transaction is waited on.
    cur.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))',
                ('v8-policy-renewal:'+context.locator.hex(),))
    _require(cur.fetchone() == (True,), 'CONCURRENT_ADMINISTRATIVE_RENEWAL')
    tables = list(_BASE_TABLES)
    if 'nexus_v6_test.media_attempts' in optional:
        tables.append('nexus_v6_test.media_attempts')
    if 'nexus_v7_test.v8_intake_states' in optional:
        # Same intake lock ordering as the fresh intake store.
        tables += ['nexus_v7_test.v8_intake_states','nexus_v7_test.v8_intake_outbox']
    cur.execute('LOCK TABLE '+','.join(tables)+' IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    b = context.fields
    cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_sessions '
                'WHERE clinic_id=%s AND calendar_id=%s ORDER BY session_id', (b['clinic_id'],b['calendar_id']))
    identities = [r[0] for r in cur.fetchall()]
    if 'nexus_v7_test.v8_intake_states' in optional:
        cur.execute('SELECT intake_id FROM nexus_v7_test.v8_intake_states '
                    'WHERE clinic_id=%s AND calendar_id=%s ORDER BY intake_id', (b['clinic_id'],b['calendar_id']))
        identities += [r[0] for r in cur.fetchall()]
    for identity in sorted(set(identities)):
        cur.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))', ('v8-session:'+identity,))
        _require(cur.fetchone() == (True,), 'SESSION_WORKER_ACTIVE')


def _matching_plan(plan, context, snapshot, *, now, fresh=True):
    _validate_plan(plan)
    _require(plan['binding_hash'] == context.locator.hex() and plan['config_sha256'] == context.config_sha256,
             'PROTECTED_CONFIGURATION_CHANGED')
    _require(snapshot['revision'] == plan['expected_revision']
             and snapshot['valid_until'] == _time(plan['old_valid_until'])
             and hmac.compare_digest(snapshot['envelope_sha256'], plan['envelope_sha256']),
             'EXPECTED_POLICY_CHANGED')
    prepared, end = _time(plan['prepared_at']), _time(plan['new_valid_until'])
    _require(prepared <= now < end <= now + MAX_DURATION
             and (not fresh or now <= prepared + PLAN_LIFETIME), 'PLAN_EXPIRED_OR_NOT_CURRENT')


def _approval(cur, plan, review_ref, now):
    _require(type(review_ref) is str and _REF.fullmatch(review_ref), 'EXACT_PLAN_REVIEW_REQUIRED')
    cur.execute('SELECT requested_at,purpose,binding_hash,config_sha256,valid_from,valid_until,'
        'request_evidence_sha256,recorded_by,recorded_at FROM '+SCHEMA+'.admin_grants WHERE request_ref=%s',
        (plan['request_ref'],))
    grant = cur.fetchone()
    _require(grant is not None and len(grant) == 9, 'NEW_ADMINISTRATIVE_GRANT_REQUIRED')
    start, end = _time(plan['requested_at']), _time(plan['new_valid_until'])
    _require(grant[:2] == (start, PURPOSE) and bytes(grant[2]).hex() == plan['binding_hash']
             and grant[3:8] == (plan['config_sha256'],start,end,plan['request_evidence_sha256'],OWNER)
             and start <= _time(grant[8]) <= now < end, 'ADMINISTRATIVE_GRANT_MISMATCH')
    cur.execute('SELECT request_ref,plan_sha256,review_evidence_sha256,recorded_by,recorded_at '
                'FROM '+SCHEMA+'.plan_reviews WHERE review_ref=%s', (review_ref,))
    review = cur.fetchone()
    _require(review is not None and len(review) == 5
             and review[:2] == (plan['request_ref'], plan_sha256(plan))
             and type(review[2]) is str and _HEX.fullmatch(review[2]) and review[3] == OWNER
             and max(_time(plan['prepared_at']),_time(grant[8])) <= _time(review[4]) <= now,
             'EXACT_PLAN_REVIEW_REQUIRED')
    cur.execute('SELECT count(*) FROM '+SCHEMA+'.admin_grants g WHERE g.binding_hash=%s '
        'AND g.request_ref<>%s AND g.valid_until>%s AND NOT EXISTS '
        '(SELECT 1 FROM '+SCHEMA+'.renewals r WHERE r.request_ref=g.request_ref)',
        (bytes.fromhex(plan['binding_hash']),plan['request_ref'],now))
    _require(cur.fetchone() == (0,), 'CONCURRENT_ADMINISTRATIVE_GRANT')


def _receipt(cur, request_ref):
    cur.execute('SELECT review_ref,plan_sha256,binding_hash,config_sha256,old_revision,new_revision,'
        'old_valid_until,new_valid_until,envelope_sha256,recorded_by,recorded_at '
        'FROM '+SCHEMA+'.renewals WHERE request_ref=%s', (request_ref,))
    return cur.fetchone()


def _verified_receipt(receipt, plan, context, snapshot):
    return (receipt is not None and len(receipt) == 11
        and receipt[1] == plan_sha256(plan) and bytes(receipt[2]) == context.locator
        and receipt[3] == context.config_sha256 == plan['config_sha256']
        and receipt[4] == plan['expected_revision'] and type(receipt[5]) is int and receipt[5] > receipt[4]
        and receipt[6:10] == (_time(plan['old_valid_until']),_time(plan['new_valid_until']),plan['envelope_sha256'],OWNER)
        and snapshot['revision'] == receipt[5] and snapshot['valid_until'] == receipt[7]
        and snapshot['envelope_sha256'] == receipt[8])


def _close(conn, *, rollback=False):
    if conn is not None:
        if rollback:
            try: conn.rollback()
            except Exception: pass
        try: conn.close()
        except Exception: pass


def prepare_renewal(connect, env, request, *, expected_revision, expected_valid_until):
    """Read-only preflight and concrete unapproved plan; never records consent."""
    conn = None
    try:
        context = _context(env)
        conn = connect()
        _require(conn.autocommit is False, 'TRANSACTION_REQUIRED')
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ')
            _owner_identity(cur)
            snapshot = _snapshot(cur, context)
            _effects_closed(cur, context, _optional_tables(cur))
            plan = build_plan(snapshot, request, binding_hash=context.locator.hex(),
                config_sha256=context.config_sha256, database_now=_database_now(cur),
                expected_revision=expected_revision, expected_valid_until=expected_valid_until)
        return dict(status='PLAN_PREPARED_NOT_APPROVED', plan=plan, plan_sha256=plan_sha256(plan),
                    writes=0, provider_requests=0)
    except RenewalDenied as exc:
        return dict(status=str(exc), writes=0, provider_requests=0)
    except Exception:
        return dict(status='PREFLIGHT_UNAVAILABLE', writes=0, provider_requests=0)
    finally:
        _close(conn, rollback=True)


def apply_renewal(connect, env, plan, *, review_ref):
    """One separately approved owner transaction. Never call on an unknown outcome.

    ``connect`` must be the protected owner_connection(env) capability. Its
    principal is independently checked here; runtime/receiver connections fail.
    The environment flag is a kill switch, never evidence of actual consent.
    """
    if env.get(OPT_IN) != 'YES':
        return dict(status='OWNER_RENEWAL_DISABLED', writes=0, provider_requests=0)
    conn, committing = None, False
    try:
        _validate_plan(plan)
        context = _context(env)
        conn = connect()
        _require(conn.autocommit is False, 'TRANSACTION_REQUIRED')
        with conn.cursor() as cur:
            _owner_identity(cur)
            optional = _optional_tables(cur)
            _lock_quiescent_scope(cur, context, optional)
            _custody(cur)
            snapshot = _snapshot(cur, context, lock=True)
            receipt = _receipt(cur, plan['request_ref'])
            if receipt is not None:
                _require(receipt[0] == review_ref and _verified_receipt(receipt,plan,context,snapshot),
                         'RECONCILIATION_REQUIRED')
                return dict(status='ALREADY_APPLIED_VERIFIED', new_revision=receipt[5],
                            writes=0, provider_requests=0)
            _effects_closed(cur, context, optional)
            now = _database_now(cur)
            _matching_plan(plan, context, snapshot, now=now)
            _approval(cur, plan, review_ref, now)
            # No OAuth token table access. Bind the exact authenticated encrypted
            # policy bytes in SQL as well as the public digest in the plan.
            end = _time(plan['new_valid_until'])
            cur.execute('UPDATE '+POLICY+' SET valid_until=%s WHERE binding_hash=%s AND revision=%s '
                'AND valid_until=%s AND key_id=%s AND nonce=%s AND ciphertext=%s '
                'AND write_enrollment_authorized AND clinic_write_consented '
                'AND NOT create_authorized AND NOT refresh_authorized AND NOT cancel_authorized '
                'AND NOT reschedule_authorized AND NOT paused AND NOT revoked RETURNING '+_COLUMNS,
                (end,context.locator,snapshot['revision'],snapshot['valid_until'],*snapshot['envelope']))
            ack = cur.fetchone()
            _require(ack is not None and type(ack[0]) is int and ack[0] > snapshot['revision']
                and ack[1] == end and tuple(ack[2:10]) == _CLOSED_FLAGS
                and (ack[10],bytes(ack[11]),bytes(ack[12])) == snapshot['envelope'], 'POLICY_CAS_FAILED')
            cur.execute('INSERT INTO '+SCHEMA+'.renewals (request_ref,review_ref,plan_sha256,binding_hash,'
                'config_sha256,old_revision,new_revision,old_valid_until,new_valid_until,envelope_sha256) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING recorded_at,recorded_by',
                (plan['request_ref'],review_ref,plan_sha256(plan),context.locator,context.config_sha256,
                 snapshot['revision'],ack[0],snapshot['valid_until'],end,snapshot['envelope_sha256']))
            audit = cur.fetchone()
            _require(audit is not None and audit[1] == OWNER and now <= _time(audit[0]) < end
                     and end <= _time(audit[0])+MAX_DURATION, 'AUDIT_ACKNOWLEDGEMENT_REQUIRED')
            _require(env.get(OPT_IN) == 'YES', 'OWNER_RENEWAL_DISABLED')
        committing = True
        conn.commit()
        return dict(status='RENEWAL_COMMIT_ACK', new_revision=ack[0], valid_until=_iso(end),
                    writes=2, provider_requests=0, plan_sha256=plan_sha256(plan))
    except Exception as exc:
        status = ('COMMIT_UNKNOWN_NO_RETRY' if committing else
                  str(exc) if isinstance(exc, RenewalDenied) else 'DENIED_OR_ROLLED_BACK')
        return dict(status=status, writes=None if committing else 0, provider_requests=0)
    finally:
        _close(conn, rollback=not committing)


def reconcile_renewal(connect, env, plan):
    """Exact readback only after uncertainty. Never retries or recommends a replay."""
    conn = None
    try:
        _validate_plan(plan)
        context = _context(env)
        conn = connect()
        _require(conn.autocommit is False, 'TRANSACTION_REQUIRED')
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ')
            _owner_identity(cur)
            _custody(cur)
            snapshot = _snapshot(cur,context)
            receipt = _receipt(cur,plan['request_ref'])
            if _verified_receipt(receipt,plan,context,snapshot):
                return dict(status='APPLIED_VERIFIED', new_revision=receipt[5], writes=0, provider_requests=0)
            if (receipt is None and plan['binding_hash'] == context.locator.hex()
                    and plan['config_sha256'] == context.config_sha256
                    and snapshot['revision'] == plan['expected_revision']
                    and snapshot['valid_until'] == _time(plan['old_valid_until'])
                    and snapshot['envelope_sha256'] == plan['envelope_sha256']):
                return dict(status='NOT_APPLIED_VERIFIED_NO_AUTO_RETRY', writes=0, provider_requests=0)
        return dict(status='RECONCILIATION_REQUIRED', writes=0, provider_requests=0)
    except Exception:
        return dict(status='RECONCILIATION_REQUIRED', writes=0, provider_requests=0)
    finally:
        _close(conn, rollback=True)


if __name__ == '__main__':
    # No auto-apply CLI, no env-file grant importer and no migration executor.
    print(json.dumps(dict(status='EXPLICIT_ADMINISTRATOR_PLAN_AND_REVIEW_REQUIRED',
                          writes=0, provider_requests=0)))
