"""Prepared default-off approved-policy READ for a delegated DB service.

No admin session impersonation, approval, role/grant issuance or Google WRITE.
Requires a real current calendar_read delegation for the authenticated DB login,
plus read-only custody of approved policy tables. Reuses the EXACT delegation
reader's connection/cipher/index. No caller DTO establishes authority.

Historical provenance means authenticated immutable approval content produced by
its reviewed writer and protected ACLs, NOT an independently verified approval
event repository or evidence that any real human approval has occurred. Current
sponsor identity is distinct from historical approver. Policy lifetime does not
inherit expiration of the approving administrator's session or role.

Host must provision actual grants/policies, shared key custody, trusted schema,
least privilege, bounded READ COMMITTED connections and redacted logs separately.
Catalog checks are narrow, not an audit of every SECURITY DEFINER or PUBLIC path.
Repeated reads are point-in-time checks, not a lease against later revocation.
"""
from .google_service_delegation_pg import (
    PostgresDatabaseServiceDelegationReader, CurrentDatabaseServiceDelegation, _principal, _PRINCIPAL, _SCOPE, _aware, _label,
)
from .google_approved_service_config_pg import (
    _decode_approved_row, _PURPOSE, _SCOPE_FIELDS, _revision, _digest,
)

_POLICY_SQL = '''SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,
 r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,
 r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h
 JOIN nexus_approved_service_config_v1.revisions r
 ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision)
 WHERE h.binding_hash=%s'''

# No FOR SHARE: read-only services must not gain UPDATE privileges just to read.
# Missing objects/catalog NULL flags fail closed, not successful absence checks.
_ACL_SQL = '''SELECT
 EXISTS(SELECT 1 FROM pg_catalog.pg_namespace n
   WHERE n.nspname='nexus_approved_service_config_v1' AND n.nspowner=%s::oid),
 EXISTS(SELECT 1 FROM pg_catalog.pg_class t JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
   WHERE n.nspname='nexus_approved_service_config_v1' AND t.relname IN ('heads','revisions','revision_seq')
   AND t.relowner=%s::oid),
 pg_catalog.has_schema_privilege(%s::oid,'nexus_approved_service_config_v1','CREATE'),
 pg_catalog.has_table_privilege(%s::oid,'nexus_approved_service_config_v1.heads','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 pg_catalog.has_any_column_privilege(%s::oid,'nexus_approved_service_config_v1.heads','INSERT,UPDATE,REFERENCES'),
 pg_catalog.has_table_privilege(%s::oid,'nexus_approved_service_config_v1.revisions','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 pg_catalog.has_any_column_privilege(%s::oid,'nexus_approved_service_config_v1.revisions','INSERT,UPDATE,REFERENCES'),
 pg_catalog.has_sequence_privilege(%s::oid,'nexus_approved_service_config_v1.revision_seq','USAGE,UPDATE')'''


class ServiceApprovedConfigUnavailable(PermissionError):
    pass


class GoogleServiceApprovedConfigReader:
    def __init__(self, *, delegation_reader, enabled=False):
        if (type(delegation_reader) is not PostgresDatabaseServiceDelegationReader
                or type(enabled) is not bool):
            raise ValueError('Explicit current database delegation reader required')
        self._reader = delegation_reader
        self._store = delegation_reader._store
        self._clock = delegation_reader._clock
        self._enabled = enabled

    def _acl(self, cursor, role_oid):
        cursor.execute(_ACL_SQL, (role_oid,) * 8)
        row = cursor.fetchone()
        if type(row) not in (tuple, list) or len(row) != 8 or any(flag is not False for flag in row):
            raise ValueError()

    def discover_current(self, *, sponsor_operator_id, clinic_id, calendar_id,
                         google_account, service_id, professional_id, unit_id, credential_ref):
        """Explicit initial discovery only; consumers must retain returned pins."""
        return self._read(dict(sponsor_operator_id=sponsor_operator_id, clinic_id=clinic_id,
            calendar_id=calendar_id, google_account=google_account, service_id=service_id,
            professional_id=professional_id, unit_id=unit_id, credential_ref=credential_ref,
            purpose='calendar_read'), None)

    def load_pinned(self, *, sponsor_operator_id, clinic_id, calendar_id,
                    google_account, service_id, professional_id, unit_id, credential_ref,
                    expected_source_ref, expected_revision, expected_config_digest):
        """All three pins required; NEVER silently discover/upgrade changed policy."""
        if (not _label(expected_source_ref) or not _revision(expected_revision)
                or not _digest(expected_config_digest)):
            raise ServiceApprovedConfigUnavailable('Current delegated approved configuration unavailable') from None
        return self._read(dict(sponsor_operator_id=sponsor_operator_id, clinic_id=clinic_id,
            calendar_id=calendar_id, google_account=google_account, service_id=service_id,
            professional_id=professional_id, unit_id=unit_id, credential_ref=credential_ref,
            purpose='calendar_read'), (expected_source_ref, expected_revision, expected_config_digest))

    def _read(self, scope, pins):
        try:
            reader, store = self._reader, self._store
            if not self._enabled or reader._enabled is not True:
                raise ValueError()
            first = reader.read(**scope)
            before = _aware(self._clock())
            with store._tx() as cursor:
                snapshot, finished = self._read_cursor(cursor, scope, pins, first, minimum=before)
            return self._finish(snapshot, first, finished)
        except Exception:
            raise ServiceApprovedConfigUnavailable('Current delegated approved configuration unavailable') from None

    def _finish(self, snapshot, first, finished):
        final = _aware(self._clock())
        if not finished <= final < min(first.valid_until, snapshot.content.valid_until):
            raise ValueError()
        return snapshot

    def _read_cursor(self, cursor, scope, pins, first, *, minimum=None):
        """Shared protected checks; no connection or transaction lifecycle."""
        reader, store = self._reader, self._store
        principal = {k: getattr(first, k) for k in _PRINCIPAL}
        grant_binding = principal | {k: getattr(first, k) for k in _SCOPE}
        binding = {k: scope[k] for k in _SCOPE_FIELDS}
        locator = store._index(_PURPOSE, [binding[k] for k in _SCOPE_FIELDS])
        before = _aware(self._clock()) if minimum is None else minimum
        cursor.execute('SHOW transaction_isolation')
        if cursor.fetchone() != ('read committed',) or _principal(cursor) != principal:
            raise ValueError()
        self._acl(cursor, principal['role_oid'])
        current, now = reader._grant(cursor, grant_binding, before)
        if current != first:
            raise ValueError()
        cursor.execute(_POLICY_SQL, (locator,))
        row = cursor.fetchone()
        snapshot = _decode_approved_row(store, row, binding, now,
            revision=pins[1] if pins else None, digest=pins[2] if pins else None)
        if pins is not None and snapshot.source_ref != pins[0]:
            raise ValueError()
        current, now = reader._grant(cursor, grant_binding, now)
        if current != first or _principal(cursor) != principal:
            raise ValueError()
        self._acl(cursor, principal['role_oid'])
        cursor.execute(_POLICY_SQL, (locator,))
        after_row = cursor.fetchone()
        if after_row != row:
            raise ValueError()
        # Revalidate exact bytes and effective interval at completion.
        checked = _decode_approved_row(store, after_row, binding, now,
            revision=snapshot.revision, digest=snapshot.config_digest)
        current, now = reader._grant(cursor, grant_binding, now)
        if checked != snapshot or current != first or _principal(cursor) != principal:
            raise ValueError()
        finished = reader._now(cursor, now, min(first.valid_until, snapshot.content.valid_until))
        if finished < snapshot.content.effective_from:
            raise ValueError()
        return snapshot, finished

    def revalidate_pinned_in_transaction(self, cursor, *, expected_delegation,
            expected_source_ref, expected_revision, expected_config_digest):
        """Re-prove expected pins and delegation using ONLY the caller cursor.

        Caller must hold the common clinic/professional occupancy lock BEFORE
        calling, and call before its first row lock. This method cannot inspect
        the caller's earlier lock order. It never acquires a replacement lock.
        Expected delegation is a comparison pin, NOT authority: actual DB
        principal, authenticated grant and ACL are checked on this cursor.
        Requires the same protected store/key custody as the preflight reader.
        READ COMMITTED checks are snapshots, not a lease against revocation.
        Any exception requires caller rollback. No commit/rollback/connect/I/O.
        """
        try:
            reader = self._reader
            if (self._enabled is not True or reader._enabled is not True
                    or cursor.connection.autocommit is not False
                    or type(expected_delegation) is not CurrentDatabaseServiceDelegation
                    or expected_delegation.purpose != 'calendar_read'
                    or not _label(expected_source_ref) or not _revision(expected_revision)
                    or not _digest(expected_config_digest)):
                raise ValueError()
            scope = {k: getattr(expected_delegation, k) for k in _SCOPE}
            if (any(not _label(v) for v in scope.values())
                    or not _digest(scope['credential_ref'])):
                raise ValueError()
            pins = (expected_source_ref, expected_revision, expected_config_digest)
            snapshot, finished = self._read_cursor(cursor, scope, pins, expected_delegation)
            return self._finish(snapshot, expected_delegation, finished)
        except Exception:
            raise ServiceApprovedConfigUnavailable('Current delegated approved configuration unavailable') from None
