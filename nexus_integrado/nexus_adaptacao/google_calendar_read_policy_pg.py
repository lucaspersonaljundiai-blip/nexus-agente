"""Read-only current Calendar policy repository; NOT deployed/provisioned.

SCHEMA_SQL is a specification requiring separate approval, never executed here.
No principal's google_link_authorized flag implies read permission or consent.
A separately approved administrator owns encrypted policy provisioning, updates
and revocation. Runtime gets SELECT only, no sequence/function/schema ownership.
Supply a fresh exclusive connection per call (no reused transaction/snapshot),
bounded TLS/statement/lock timeouts, and redact driver parameters/errors.
"""
import json
from zoneinfo import ZoneInfo

from .google_gate import CalendarScope
from .google_oauth_backend_http import OperatorContext, _aware
from .google_oauth_pg_storage import EnvelopeCipher, _digest, _unique_object
from .google_operator_calendar_reader import CurrentCalendarReadPolicy

SCHEMA_SQL = """
CREATE SCHEMA nexus_calendar_policy_v1;
CREATE SEQUENCE nexus_calendar_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_calendar_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision > 0),
 valid_until TIMESTAMPTZ NOT NULL,
 read_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_consented BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_calendar_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_calendar_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_calendar_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_calendar_policy_v1.bump_revision();
"""
# Do not reset/cycle/reseed the sequence or disable the trigger. Deployment must
# ensure only the approved policy administrator can mutate rows; runtime is a
# nonowner with SELECT only. This module never applies grants or creates rows.


class CalendarReadPolicyRejected(PermissionError):
    """Sanitized denial, indistinguishable absent/foreign/malformed policy."""


def _text(value):
    if (type(value) is not str or not 1 <= len(value) <= 512
            or any(ord(c) < 33 or ord(c) == 127 for c in value)):
        raise ValueError()
    return value


class PostgresCalendarReadPolicyRepository:
    """Fresh per-call policy snapshot, not a lock/lease on provider requests.

    Reader composition must compare every returned field/revision immediately
    before AND after each provider page and discard any changed result. Changes
    can still race the external request; this cannot guarantee instantaneous
    revocation. Never cache the returned record or use it as a persisted grant.

    Provisioning format: envelope purpose 'calendar-read-policy', locator equal
    to binding_hash. Exact JSON fields are the four binding fields plus
    professional_id, unit_id, calendar_timezone. Binding index is HMAC over
    [operator_id, clinic_id, calendar_id, google_account], domain below. The key
    must be independently protected and stable; no keys are generated here.

    An administrator may explicitly provision PostgreSQL positive infinity as
    valid_until for consent lasting until revocation. Project ONLY that value
    to the authenticated session/delegation deadline before driver decoding:
    Python datetime cannot represent PostgreSQL infinity. Finite policy expiry
    remains unchanged. This projection never renews a session or delegation,
    changes stored consent, or bypasses flags, envelope checks and rechecks.
    """
    def __init__(self, connect, cipher, *, index_key, clock):
        if (not callable(connect) or type(cipher) is not EnvelopeCipher
                or type(index_key) is not bytes or len(index_key) != 32
                or not callable(clock)):
            raise ValueError('Explicit Calendar policy dependencies required')
        self._connect, self._cipher = connect, cipher
        self._index_key, self._clock = index_key, clock

    def __repr__(self):
        return 'PostgresCalendarReadPolicyRepository(<trusted dependencies>)'

    def load_read_policy(self, context):
        if type(context) is not OperatorContext:
            raise CalendarReadPolicyRejected('Current Calendar read policy unavailable') from None
        return self._load_binding(dict(operator_id=context.operator_id,
            clinic_id=context.clinic_id, calendar_id=context.calendar_id,
            google_account=context.expected_google_account), context.expires_at)

    def _load_binding(self, binding, deadline, *, expected_principal=None):
        """Internal custody lookup, NOT authorization or an alternate human API.

        Service composition supplies a current protected delegation deadline;
        human entry point above retains its exact OperatorContext requirement.
        """
        connection = cursor = None
        try:
            before = _aware(self._clock())
            deadline = _aware(deadline)
            if (type(binding) is not dict or set(binding) !=
                    {'operator_id', 'clinic_id', 'calendar_id', 'google_account'}
                    or before >= deadline):
                raise ValueError()
            binding = {key: binding[key] for key in
                       ('operator_id', 'clinic_id', 'calendar_id', 'google_account')}
            values = [_text(value) for value in binding.values()]
            locator = _digest(self._index_key, 'calendar-read-policy-binding', values)
            connection = self._connect()
            if getattr(connection, 'autocommit', None) is not False:
                raise ValueError()
            cursor = connection.cursor()
            if expected_principal is not None:
                from .google_service_delegation_pg import _principal
                from .google_service_read_credential import _check_source_read_custody
                if _principal(cursor) != expected_principal:raise ValueError()
                _check_source_read_custody(cursor,expected_principal,'policy')
            cursor.execute(
                "SELECT revision,CASE WHEN valid_until = 'infinity'::timestamptz "
                'THEN %s::timestamptz ELSE valid_until END,'
                'read_authorized,clinic_consented,paused,revoked,'
                'key_id,nonce,ciphertext,clock_timestamp() '
                'FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s',
                (deadline, locator))
            row = cursor.fetchone()
            if expected_principal is not None:
                _check_source_read_custody(cursor,expected_principal,'policy')
                if _principal(cursor) != expected_principal:raise ValueError()
            connection.commit()
            if row is None or len(row) != 10:
                raise ValueError()
            revision, expiry, authorized, consented, paused, revoked = row[:6]
            if (type(revision) is not int or not 1 <= revision <= 9223372036854775807
                    or any(type(flag) is not bool for flag in
                           (authorized, consented, paused, revoked))
                    or _aware(row[9]) >= _aware(expiry)):
                raise ValueError()
            plaintext = self._cipher.open('calendar-read-policy', locator, row[6:9])
            if type(plaintext) is not bytes or len(plaintext) > 16384:
                raise ValueError()
            data = json.loads(plaintext, object_pairs_hook=_unique_object)
            if (type(data) is not dict or set(data) != set(binding) |
                    {'professional_id', 'unit_id', 'calendar_timezone'}):
                raise ValueError()
            if any(_text(data[key]) != value for key, value in binding.items()):
                raise ValueError()
            scope = CalendarScope(binding['calendar_id'], _text(data['professional_id']),
                                  _text(data['unit_id']))
            zone = _text(data['calendar_timezone'])
            ZoneInfo(zone)
            now = _aware(self._clock())
            if now < before or now >= expiry or now >= deadline:
                raise ValueError()
            return CurrentCalendarReadPolicy(binding['operator_id'], binding['clinic_id'],
                binding['google_account'], scope, zone, str(revision), expiry,
                authorized, consented, paused, revoked)
        except Exception:
            if connection is not None:
                try:
                    connection.rollback()
                except Exception:
                    pass
            raise CalendarReadPolicyRejected('Current Calendar read policy unavailable') from None
        finally:
            for resource in (cursor, connection):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception:
                        pass

