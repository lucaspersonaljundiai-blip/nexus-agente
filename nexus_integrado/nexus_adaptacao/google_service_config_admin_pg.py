"""Default-deny protected-role reader; NOT a role/approval issuer or WRITE grant.

Identity comes only from the existing verified Google operator session repository.
An independently authorized administrator must provision the separate role table
and its least-privilege ACLs. No existing principal, Calendar permission or local
'demo clinic_admin' role implicitly grants approve_service_config. This module
never provisions roles, approves content, reserves an approval event or exposes a
route. DDL is separate unexecuted review material. Reads are point-in-time checks,
not leases against concurrent revocation; future approval must revalidate them.
"""
from dataclasses import dataclass
from datetime import datetime

from .google_create_booking import _label
from .google_oauth_backend_http import OperatorContext
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_operator_login_pg import PostgresOperatorLoginStore

_PERMISSION = 'approve_service_config'
_PURPOSE = 'service-config-administrator-v1'
_ISSUER = 'https://accounts.google.com'
_BINDING_FIELDS = ('issuer', 'subject', 'operator_id', 'clinic_id', 'calendar_id',
                   'service_id', 'professional_id', 'unit_id')


class ServiceConfigAuthorityUnavailable(PermissionError):
    pass


@dataclass(frozen=True, repr=False)
class CurrentServiceConfigApprovalAuthority:
    """Current explicit role only: NOT approved content, an event or Google WRITE.

    revision is the monotonic authorization fence. It must be compared again at
    any future approval transaction; this reader itself performs no approval.
    """
    issuer: str
    subject: str
    operator_id: str
    clinic_id: str
    calendar_id: str
    service_id: str
    professional_id: str
    unit_id: str
    grant_ref: str
    revision: int
    valid_from: datetime
    valid_until: datetime
    permission: str = _PERMISSION


def _aware(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError()
    return value


class PostgresServiceConfigAdminReader:
    def __init__(self, *, session_store, resolve_operator, clock, enabled=False):
        if (type(session_store) is not PostgresOperatorLoginStore
                or type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or getattr(resolve_operator._load, '__self__', None) is not session_store
                or getattr(resolve_operator._load, '__func__', None)
                    is not PostgresOperatorLoginStore.load_session_by_digest
                or not callable(clock) or type(enabled) is not bool):
            raise ValueError('Explicit verified session custody required')
        self._store = session_store
        self._resolve = resolve_operator
        self._clock = clock
        self._enabled = enabled

    def __repr__(self):
        return 'PostgresServiceConfigAdminReader(<protected role reader>)'

    def _read(self, binding, minimum, session_expiry):
        store = self._store
        locator = store._index(_PURPOSE, [binding[name] for name in _BINDING_FIELDS])
        with store._tx() as cursor:
            cursor.execute('SHOW transaction_isolation')
            if cursor.fetchone() != ('read committed',):
                raise ValueError()
            started = store._now(cursor, minimum, session_expiry)
            cursor.execute('''SELECT revision,valid_from,valid_until,
                permission_enabled,paused,revoked,key_id,nonce,ciphertext
                FROM nexus_service_config_admin_v1.grants WHERE binding_hash=%s''',
                (locator,))
            row = cursor.fetchone()
            if row is None or len(row) != 9:
                raise ValueError()
            revision, valid_from, valid_until, allowed, paused, revoked, *envelope = row
            if (type(revision) is not int or revision <= 0
                    or allowed is not True or paused is not False or revoked is not False
                    or not _aware(valid_from) <= started < _aware(valid_until)):
                raise ValueError()
            payload = store._open(_PURPOSE, locator, envelope)
            if (type(payload) is not dict
                    or set(payload) != set(_BINDING_FIELDS) | {'grant_ref', 'permission'}
                    or any(payload[name] != binding[name] for name in _BINDING_FIELDS)
                    or payload['permission'] != _PERMISSION
                    or not _label(payload['grant_ref'])):
                raise ValueError()
            deadline = min(valid_until, session_expiry)
            finished = store._now(cursor, started, deadline)
        snapshot = CurrentServiceConfigApprovalAuthority(**binding,
            grant_ref=payload['grant_ref'], revision=revision,
            valid_from=valid_from, valid_until=deadline)
        return snapshot, finished

    def read(self, environ, *, service_id, professional_id, unit_id):
        """Scope IDs select an EXACT protected grant; they confer no authority.

        Subject is the session context's expected_google_account ONLY because
        the exact PostgresOperatorLoginStore lookup checks it against principal
        issuer/sub and subject_hash, populated by the verified OIDC login path.
        It is never an email, connector profile or a caller-supplied account.
        """
        try:
            if not self._enabled:
                raise ValueError()
            if not all(_label(value) for value in (service_id, professional_id, unit_id)):
                raise ValueError()
            before = _aware(self._clock())
            context = self._resolve(environ)
            after_session = _aware(self._clock())
            if (type(context) is not OperatorContext or after_session < before
                    or after_session >= _aware(context.expires_at)):
                raise ValueError()
            binding = dict(issuer=_ISSUER, subject=context.expected_google_account,
                operator_id=context.operator_id, clinic_id=context.clinic_id,
                calendar_id=context.calendar_id, service_id=service_id,
                professional_id=professional_id, unit_id=unit_id)
            if not all(_label(value) for value in binding.values()):
                raise ValueError()
            first, checked = self._read(binding, after_session, context.expires_at)
            # Session lookup can block; re-read the grant afterward so revocation
            # during that lookup cannot hide behind the earlier role snapshot.
            if self._resolve(environ) != context:
                raise ValueError()
            after_recheck = _aware(self._clock())
            if not checked <= after_recheck < first.valid_until:
                raise ValueError()
            second, checked = self._read(binding, after_recheck, context.expires_at)
            final = _aware(self._clock())
            if first != second or not checked <= final < second.valid_until:
                raise ValueError()
            return second
        except Exception:
            raise ServiceConfigAuthorityUnavailable('Service configuration authority unavailable') from None
