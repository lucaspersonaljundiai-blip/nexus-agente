"""Prepared admin-only custody of immutable approved service configurations.

No HTTP route, role issuer, schema bootstrap, worker, offer or booking is supplied.
An explicit approve() invocation requires an independently provisioned current
approve_service_config role. Merely logging in never approves content. Optional v2 scheduling content is explicit configuration, not availability. V1
without scheduling_rules remains readable but insufficient for availability. No real
human approval is asserted by this code or its synthetic tests.

Both approve and load_current are ADMIN-only in this slice. An ordinary offer or
headless reader still needs a separately reviewed authorization boundary. Policy
validity is independent of the approving session/grant lifetime: those authorize
the approval action, not the lifetime of the resulting policy. Future-dated head
replacement makes current reads unavailable until effective; no old-head fallback.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from .google_approved_scheduling_content import (
    ApprovedSchedulingContent, scheduling_data, scheduling_from_data, MAX_SCHEDULING_CANONICAL_BYTES,
)
from .google_create_booking import _label
from .google_service_config_admin_pg import (
    PostgresServiceConfigAdminReader, _aware, _BINDING_FIELDS, _PERMISSION,
    _PURPOSE as _GRANT_PURPOSE,
)

# Scheduling content + bounded scope/approval metadata and AES-GCM's 16-byte tag.
# Check before decrypt/bytes() so an oversized corrupt DB record never allocates
# a second large ciphertext/plaintext buffer. No v1 canonical bytes are changed.
_MAX_APPROVED_CIPHERTEXT_BYTES = MAX_SCHEDULING_CANONICAL_BYTES + 32768 + 16
_PURPOSE = 'approved-service-config-v1'
_SCOPE_FIELDS = ('clinic_id', 'calendar_id', 'service_id', 'professional_id', 'unit_id')
_GRANT_COLUMNS = 'revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext'


class ApprovedServiceConfigUnavailable(PermissionError):
    pass


@dataclass(frozen=True)
class ServiceConfigContent:
    service_id: str
    professional_id: str
    unit_id: str
    duration_minutes: int
    buffer_before_seconds: int
    buffer_after_seconds: int
    time_zone: str
    effective_from: datetime
    valid_until: datetime
    scheduling_rules: ApprovedSchedulingContent | None = None


@dataclass(frozen=True, repr=False)
class ApprovedServiceConfig:
    """Immutable policy snapshot; neither Google WRITE nor booking permission."""
    source_ref: str
    revision: int
    config_digest: str
    clinic_id: str
    calendar_id: str
    content: ServiceConfigContent
    approval_event_ref: str
    approver_ref: str
    approver_subject: str
    administrative_grant_ref: str
    administrative_grant_revision: int
    approved_at: datetime
    supersedes_revision: int | None


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False)


def _instant(value):
    from datetime import timezone
    return _aware(value).astimezone(timezone.utc).isoformat(timespec='microseconds')


def _content_data(content):
    if type(content) is not ServiceConfigContent:
        raise ValueError()
    if not all(_label(value) for value in (content.service_id, content.professional_id,
                                          content.unit_id, content.time_zone)):
        raise ValueError()
    ZoneInfo(content.time_zone)
    for value, lower, upper in ((content.duration_minutes, 1, 1440),
            (content.buffer_before_seconds, 0, 86400), (content.buffer_after_seconds, 0, 86400)):
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError()
    if not _aware(content.effective_from) < _aware(content.valid_until):
        raise ValueError()
    # Exact legacy v1 serialization: do not add an absent/null optional field.
    data = {name: getattr(content, name) for name in ServiceConfigContent.__dataclass_fields__
            if name != 'scheduling_rules'}
    if content.scheduling_rules is not None:
        data['scheduling_rules'] = scheduling_data(content.scheduling_rules,
            duration_minutes=content.duration_minutes, buffer_before_seconds=content.buffer_before_seconds,
            buffer_after_seconds=content.buffer_after_seconds)
    data['effective_from'] = _instant(content.effective_from)
    data['valid_until'] = _instant(content.valid_until)
    return data


def _revision(value):
    return type(value) is int and value > 0


def _digest(value):
    return (type(value) is str and len(value) == 64
            and all(character in '0123456789abcdef' for character in value))


def _decode_approved_row(store, row, binding, now, *, revision=None, digest=None, expected_data=None):
    """Pure protected-record validation shared by authorized readers.

    This function does NOT establish caller authority or current head freshness.
    Historical approval metadata is authenticated custody, not proof of a live
    approver session or a newly performed human approval.
    """
    service_id, professional_id, unit_id = (binding[name] for name in
        ('service_id', 'professional_id', 'unit_id'))
    if (row is None or len(row) != 12 or row[1] is not None or row[2] is not None
            or not _revision(row[3]) or not _label(row[0])):
        raise ValueError()
    ciphertext = row[11]
    if type(ciphertext) not in (bytes, bytearray, memoryview):
        raise ValueError()
    ciphertext_bytes = ciphertext.nbytes if type(ciphertext) is memoryview else len(ciphertext)
    if not 16 <= ciphertext_bytes <= _MAX_APPROVED_CIPHERTEXT_BYTES:
        raise ValueError()
    locator = store._index(_PURPOSE, [binding[name] for name in _SCOPE_FIELDS])
    data = store._open(_PURPOSE, locator, row[9:])
    keys = {'schema_version','source_ref','revision',*_SCOPE_FIELDS,'content',
            'approval_event_ref','approver_ref','approver_subject','administrative_grant_ref',
            'administrative_grant_revision','approved_at','supersedes_revision'}
    if (type(data) is not dict or set(data) != keys or type(data['schema_version']) is not int
            or data['schema_version'] not in (1, 2) or not _revision(data['revision'])
            or data['revision'] != row[3] or data['source_ref'] != row[0]
            or any(data[name] != binding[name] for name in _SCOPE_FIELDS)
            or not all(_label(data[name]) for name in ('approval_event_ref','approver_ref',
                                                     'approver_subject','administrative_grant_ref'))
            or not _revision(data['administrative_grant_revision'])):
        raise ValueError()
    actual = sha256(_canonical(data).encode('utf-8')).hexdigest()
    if bytes(row[4]) != bytes.fromhex(actual) or (revision is not None and (revision, digest) != (row[3], actual)):
        raise ValueError()
    if type(data['content']) is not dict:
        raise ValueError()
    content_data = dict(data['content'])
    expected_fields = set(ServiceConfigContent.__dataclass_fields__) - {'scheduling_rules'}
    if data['schema_version'] == 2:
        expected_fields.add('scheduling_rules')
    if set(content_data) != expected_fields:
        raise ValueError()
    if data['schema_version'] == 2:
        content_data['scheduling_rules'] = scheduling_from_data(content_data['scheduling_rules'])
    for name in ('effective_from','valid_until'):
        content_data[name] = datetime.fromisoformat(content_data[name])
    content = ServiceConfigContent(**content_data)
    if (_content_data(content) != data['content']
            or (content.service_id,content.professional_id,content.unit_id) !=
               (service_id,professional_id,unit_id)
            or _instant(row[5]) != _instant(content.effective_from)
            or _instant(row[6]) != _instant(content.valid_until)
            or _instant(row[7]) != data['approved_at'] or row[7] > now
            or data['supersedes_revision'] != row[8]
            or (data['supersedes_revision'] is not None and not _revision(data['supersedes_revision']))
            or (row[8] is not None and (not _revision(row[8]) or row[8] >= row[3]))
            or (expected_data is not None and data != expected_data)):
        raise ValueError()
    return ApprovedServiceConfig(row[0], row[3], actual, binding['clinic_id'], binding['calendar_id'],
        content, data['approval_event_ref'], data['approver_ref'], data['approver_subject'],
        data['administrative_grant_ref'], data['administrative_grant_revision'], row[7], row[8])


class GoogleApprovedServiceConfigStore:
    def __init__(self, *, administrative_reader, enabled=False, grant_lock_function=False):
        if (type(administrative_reader) is not PostgresServiceConfigAdminReader
                or type(enabled) is not bool or type(grant_lock_function) is not bool):
            raise ValueError('Explicit protected administrator reader required')
        self._reader = administrative_reader
        self._store = administrative_reader._store
        self._clock = administrative_reader._clock
        self._enabled = enabled
        self._grant_lock_function = grant_lock_function

    def _authority(self, environ, service_id, professional_id, unit_id):
        if not self._enabled or self._reader._enabled is not True:
            raise ValueError()
        context = self._reader._resolve(environ)
        authority = self._reader.read(environ, service_id=service_id,
                                      professional_id=professional_id, unit_id=unit_id)
        if (authority.operator_id, authority.subject, authority.clinic_id, authority.calendar_id) != (
                context.operator_id, context.expected_google_account, context.clinic_id, context.calendar_id):
            raise ValueError()
        binding = {name: getattr(authority, name) for name in _SCOPE_FIELDS}
        locator = self._store._index(_PURPOSE, [binding[name] for name in _SCOPE_FIELDS])
        return context, authority, binding, locator

    def _lock_grant(self, cursor, authority, minimum):
        binding = {name: getattr(authority, name) for name in _BINDING_FIELDS}
        locator = self._store._index(_GRANT_PURPOSE, [binding[name] for name in _BINDING_FIELDS])
        cursor.execute('SHOW transaction_isolation')
        if cursor.fetchone() != ('read committed',):
            raise ValueError()
        # Consistent grant -> head ordering. A concurrent UPDATE/revocation must
        # wait for this transaction; acquiring SHARE does not issue a grant.
        if self._grant_lock_function:
            # Fixed reviewed definer function acquires the same row lock without
            # giving the approval endpoint UPDATE authority over its own grant.
            cursor.execute('SELECT * FROM nexus_service_config_admin_v1.lock_grant_for_approval(%s)', (locator,))
        else:
            cursor.execute(f'''SELECT {_GRANT_COLUMNS} FROM nexus_service_config_admin_v1.grants
                WHERE binding_hash=%s FOR SHARE''', (locator,))
        row = cursor.fetchone()
        now = self._store._now(cursor, minimum, authority.valid_until)
        if (row is None or len(row) != 9 or type(row[0]) is not int
                or row[0] != authority.revision or row[1] != authority.valid_from
                or not _aware(row[1]) <= now < _aware(row[2])
                or row[2] < authority.valid_until or row[3:6] != (True, False, False)
                or any(type(flag) is not bool for flag in row[3:6])):
            raise ValueError()
        body = self._store._open(_GRANT_PURPOSE, locator, row[6:])
        if body != dict(binding, grant_ref=authority.grant_ref, permission=_PERMISSION):
            raise ValueError()
        return now

    def _finish_check(self, cursor, environ, context, authority, minimum):
        # Session recheck is read-only; never call the grant reader while holding
        # locks. The grant itself is locked and verified in this transaction.
        if self._reader._resolve(environ) != context:
            raise ValueError()
        now = _aware(self._clock())
        if now < minimum:
            raise ValueError()
        return self._store._now(cursor, now, min(context.expires_at, authority.valid_until))

    def approve(self, environ, content, *, expected_current_revision):
        """Explicit approval action; None means first-only, integer exact replace.

        No retry on uncertain INSERT/COMMIT/read-back. Opaque IDs and approved_at
        come from the server; patient payload cannot supply approval provenance.
        Any replacement generates a new immutable revision and audit event.
        Revoked heads cannot be replaced: reactivation/audit is a separate,
        unimplemented administrative protocol, never an implicit NULL reset.
        """
        try:
            material = _content_data(content)
            if expected_current_revision is not None and not _revision(expected_current_revision):
                raise ValueError()
            context, authority, binding, locator = self._authority(environ,
                content.service_id, content.professional_id, content.unit_id)
            before = _aware(self._clock())
            with self._store._tx() as cursor:
                approved_at = self._lock_grant(cursor, authority, before)
                if content.valid_until <= approved_at:
                    raise ValueError()
                cursor.execute('''SELECT source_ref,revision,revoked_at,revocation_ref FROM nexus_approved_service_config_v1.heads
                    WHERE binding_hash=%s FOR UPDATE''', (locator,))
                head = cursor.fetchone()
                if expected_current_revision is None:
                    if head is not None:
                        raise ValueError()
                    source_ref = uuid4().hex
                else:
                    if (head is None or len(head) != 4 or not _label(head[0])
                            or type(head[1]) is not int or head[1] != expected_current_revision
                            or head[2] is not None or head[3] is not None):
                        raise ValueError()
                    source_ref = head[0]
                cursor.execute("SELECT nextval('nexus_approved_service_config_v1.revision_seq')")
                revision = cursor.fetchone()[0]
                if not _revision(revision) or (head is not None and revision <= head[1]):
                    raise ValueError()
                data = dict(schema_version=2 if content.scheduling_rules is not None else 1,
                            source_ref=source_ref, revision=revision,
                    **binding, content=material, approval_event_ref=uuid4().hex,
                    approver_ref=authority.operator_id, approver_subject=authority.subject,
                    administrative_grant_ref=authority.grant_ref,
                    administrative_grant_revision=authority.revision,
                    approved_at=_instant(approved_at), supersedes_revision=expected_current_revision)
                # Complete canonical content+scope+revision+approval provenance.
                # Integrity digest only: protected role and DB custody authorize.
                digest = sha256(_canonical(data).encode('utf-8')).hexdigest()
                envelope = self._store._seal(_PURPOSE, locator, data)
                cursor.execute('''INSERT INTO nexus_approved_service_config_v1.revisions
                    (binding_hash,revision,source_ref,config_digest,valid_from,valid_until,
                     approved_at,supersedes_revision,key_id,nonce,ciphertext)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (locator, revision, source_ref, bytes.fromhex(digest), content.effective_from,
                     content.valid_until, approved_at, expected_current_revision, *envelope))
                if head is None:
                    cursor.execute('''INSERT INTO nexus_approved_service_config_v1.heads
                        (binding_hash,source_ref,revision,updated_at)
                        VALUES (%s,%s,%s,%s) RETURNING revision''',
                        (locator, source_ref, revision, approved_at))
                else:
                    cursor.execute('''UPDATE nexus_approved_service_config_v1.heads
                        SET revision=%s,updated_at=%s
                        WHERE binding_hash=%s AND source_ref=%s AND revision=%s
                        AND revoked_at IS NULL AND revocation_ref IS NULL RETURNING revision''',
                        (revision, approved_at, locator, source_ref, expected_current_revision))
                if cursor.fetchone() != (revision,):
                    raise ValueError()
                finished = self._finish_check(cursor, environ, context, authority, approved_at)
                if finished >= content.valid_until:
                    raise ValueError()
            # Independent fresh transaction, not a success inferred from INSERT.
            # A future-dated revision may be verified here but cannot be loaded
            # as effective. Grant/session expiry after commit => unavailable.
            return self._load(environ, content.service_id, content.professional_id,
                content.unit_id, revision, digest, effective_only=False, expected_data=data)
        except Exception:
            raise ApprovedServiceConfigUnavailable('Approved configuration unavailable; reconcile uncertain approval') from None

    def load_current(self, environ, *, service_id, professional_id, unit_id,
                     expected_revision=None, expected_config_digest=None):
        """Admin-only discovery when both expectations None; otherwise exact pin.

        Never returns an older revision when a future-dated or revoked head is
        unavailable. No role/session expiry retroactively revokes policy content.
        """
        try:
            return self._load(environ, service_id, professional_id, unit_id,
                              expected_revision, expected_config_digest, effective_only=True)
        except Exception:
            raise ApprovedServiceConfigUnavailable('Approved configuration unavailable') from None

    def _load(self, environ, service_id, professional_id, unit_id, revision, digest,
              *, effective_only, expected_data=None):
        if (revision is None) != (digest is None):
            raise ValueError()
        if revision is not None and (not _revision(revision) or not _digest(digest)):
            raise ValueError()
        context, authority, binding, locator = self._authority(environ, service_id, professional_id, unit_id)
        before = _aware(self._clock())
        with self._store._tx() as cursor:
            now = self._lock_grant(cursor, authority, before)
            cursor.execute('''SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,
                r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,
                r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h
                JOIN nexus_approved_service_config_v1.revisions r
                  ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision)
                WHERE h.binding_hash=%s FOR SHARE OF h''', (locator,))
            row = cursor.fetchone()
            snapshot = _decode_approved_row(self._store, row, binding, now,
                revision=revision, digest=digest, expected_data=expected_data)
            content = snapshot.content
            finished = self._finish_check(cursor, environ, context, authority, now)
            if finished >= content.valid_until or (effective_only and finished < content.effective_from):
                raise ValueError()
        final = _aware(self._clock())
        if not finished <= final < min(authority.valid_until, context.expires_at, content.valid_until):
            raise ValueError()
        return snapshot
