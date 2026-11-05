"""Process-local access-token refresh cache; no DB, HTTP, grants or I/O on import.

The trusted source loader must freshly check exact READ custody, envelope,
enrollment locks and shared refresh fence on EVERY invocation. It may return an
expired access token, never an unauthenticated refresh token. The authorization
callback must revalidate the original operator/session/policy and return True.
Neither source checks nor authorization decisions are cached here.

One instance must belong to the single worker/backend, not to each HTTP reader.
Refresh errors and unexpected rotation hold that source envelope in this process
without retry. A rotated refresh token is retained privately in memory. Neither
that token nor the hold survives process loss: this is NOT durable reconciliation
or a guarantee against repetition after restart. No persistence is provided.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hmac
import re
from threading import Condition
import time

from .google_oauth_backend_http import VerifiedAccountBinding
from .google_oauth_pg_storage import StoredGoogleReadCredential

_READ = 'https://www.googleapis.com/auth/calendar.events.readonly'
_SCOPES = ((_READ,), (_READ, 'openid'))
_REASONS = frozenset({'disabled','binding','authorization','source','source_changed',
                     'clock','busy','capacity','credential','refresh_uncertain',
                     'refresh_rotated','refresh_held'})


class ReadRefreshUnavailable(PermissionError):
    def __init__(self, reason='source'):
        self.reason = reason if reason in _REASONS else 'source'
        super().__init__('READ refresh unavailable: ' + self.reason)


@dataclass(frozen=True, repr=False)
class ReadRefreshSource:
    """Private authenticated source; never serialize or return from an HTTP API."""
    credential: StoredGoogleReadCredential = field(repr=False)
    refresh_token: str = field(repr=False, compare=False)

    def __repr__(self):
        return 'ReadRefreshSource(<redacted>, authorization_granted=False)'


@dataclass(repr=False)
class _Entry:
    credential: object = None
    held: str | None = None
    rotated_refresh_token: str | None = field(default=None, repr=False)


def _token(value):
    return (type(value) is str and 32 <= len(value) <= 4096
            and all(33 <= ord(c) <= 126 for c in value))


def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


def _binding(binding):
    if type(binding) is not VerifiedAccountBinding:
        raise ReadRefreshUnavailable('binding')
    values = binding.clinic_id, binding.calendar_id, binding.google_account
    if any(type(v) is not str or not 1 <= len(v) <= 512
           or any(ord(c) < 33 or ord(c) == 127 for c in v) for v in values):
        raise ReadRefreshUnavailable('binding')
    return values


def _validate_credential(credential, fields):
    if (type(credential) is not StoredGoogleReadCredential
            or (credential.clinic_id,credential.calendar_id,credential.google_account) != fields
            or not _token(credential.access_token) or not _aware(credential.expires_at)
            or type(credential.granted_scopes) is not tuple or credential.granted_scopes not in _SCOPES
            or type(credential.read_envelope_ref) is not str
            or re.fullmatch('[0-9a-f]{64}',credential.read_envelope_ref) is None):
        raise ReadRefreshUnavailable('credential')


def _same_credential(left, right):
    # StoredGoogleReadCredential deliberately excludes its token from equality.
    return left == right and hmac.compare_digest(left.access_token,right.access_token)


def _same_source(left, right):
    return (_same_credential(left.credential,right.credential)
            and hmac.compare_digest(left.refresh_token,right.refresh_token))


class MemoryReadRefresher:
    """Singleflight per binding; access cache per authenticated source envelope.

    exchange(refresh_token=...) must make at most one bounded provider attempt,
    return the OAuth JSON object and never retry or log credentials. It may close
    over the configured client credentials. All dependency exceptions are hidden.
    check_current does not authorize: the host must check session and policy too,
    before and after EVERY Calendar provider page.
    """
    def __init__(self, *, load_source, exchange, clock, enabled=False,
                 wait_seconds=20, max_entries=32):
        if (any(not callable(v) for v in (load_source,exchange,clock))
                or type(enabled) is not bool or type(wait_seconds) not in (int,float)
                or not 0 < wait_seconds <= 30 or type(max_entries) is not int
                or not 1 <= max_entries <= 256):
            raise ValueError('Explicit READ refresh dependencies required')
        self._source_loader,self._exchange,self._clock = load_source,exchange,clock
        self._enabled,self._wait,self._maximum = enabled,wait_seconds,max_entries
        self._condition = Condition()
        self._entries,self._running,self._last_clock = {},set(),None

    def __repr__(self):
        return 'MemoryReadRefresher(<redacted>, authorization_granted=False)'

    def _now(self):
        try:
            with self._condition:
                # Serialize clock sampling too: a preempted thread must not
                # compare an older sample with another thread's later sample.
                now = self._clock()
                if not _aware(now) or (self._last_clock is not None and now < self._last_clock):
                    raise ReadRefreshUnavailable('clock')
                self._last_clock = now
            return now
        except Exception:
            raise ReadRefreshUnavailable('clock') from None

    @staticmethod
    def _authorize(authorize):
        try:
            if not callable(authorize) or authorize() is not True:
                raise ValueError()
        except Exception:
            raise ReadRefreshUnavailable('authorization') from None

    def _source(self, binding):
        fields = _binding(binding)
        self._now()
        try:
            source = self._source_loader(binding)
            if type(source) is not ReadRefreshSource or not _token(source.refresh_token):
                raise ValueError()
            _validate_credential(source.credential,fields)
        except Exception:
            raise ReadRefreshUnavailable('source') from None
        return source,self._now()

    @staticmethod
    def _key(fields, source):
        return fields,source.credential.read_envelope_ref

    @staticmethod
    def _ready(credential, now):
        return credential is not None and credential.expires_at > now + timedelta(minutes=2)

    def _entry(self, key):
        # Called under the condition lock. Never evict a held/uncertain source;
        # replacing the DB envelope permits a distinct current source to proceed.
        entry = self._entries.get(key)
        if entry is None:
            for old in tuple(self._entries):
                value = self._entries[old]
                if old[0] == key[0] and old != key and not value.held and old[0] not in self._running:
                    del self._entries[old]
            if len(self._entries) >= self._maximum:
                raise ReadRefreshUnavailable('capacity')
            entry = self._entries[key] = _Entry()
        return entry

    def check_current(self, binding, credential):
        """Fresh source/fence checks and token identity; no HTTP or authorization."""
        if not self._enabled:raise ReadRefreshUnavailable('disabled')
        fields = _binding(binding)
        _validate_credential(credential,fields)
        source,now = self._source(binding)
        if credential.read_envelope_ref != source.credential.read_envelope_ref:
            raise ReadRefreshUnavailable('source_changed')
        key = self._key(fields,source)
        with self._condition:
            entry = self._entries.get(key)
            if entry is not None and entry.held:
                raise ReadRefreshUnavailable(entry.held)
            if not (_same_credential(credential,source.credential)
                    or (entry is not None and entry.credential is not None
                        and _same_credential(credential,entry.credential))):
                raise ReadRefreshUnavailable('credential')
        if not self._ready(credential,now) or not self._ready(credential,self._now()):
            raise ReadRefreshUnavailable('credential')
        return True

    def _refresh(self, binding, source, entry, authorize):
        fields = _binding(binding)
        requested = False
        try:
            self._authorize(authorize)
            current,_ = self._source(binding)
            if not _same_source(current,source):raise ReadRefreshUnavailable('source_changed')
            self._authorize(authorize)
            sent_at = self._now()
            requested = True
            result = self._exchange(refresh_token=source.refresh_token)
            if type(result) is not dict:raise ValueError()
            rotated = result.get('refresh_token',source.refresh_token)
            if _token(rotated) and not hmac.compare_digest(rotated,source.refresh_token):
                with self._condition:
                    entry.rotated_refresh_token = rotated
                    entry.held = 'refresh_rotated'
                raise ReadRefreshUnavailable('refresh_rotated')
            scopes,seconds = result.get('scope'),result.get('expires_in')
            if (result.get('token_type') != 'Bearer' or not _token(result.get('access_token'))
                    or not _token(rotated) or type(seconds) is not int or not 300 <= seconds <= 86400
                    or type(scopes) is not str or len(scopes.split()) != len(source.credential.granted_scopes)
                    or set(scopes.split()) != set(source.credential.granted_scopes)):
                raise ValueError()
            credential = StoredGoogleReadCredential(*fields,result['access_token'],
                sent_at+timedelta(seconds=seconds),source.credential.granted_scopes,
                source.credential.read_envelope_ref)
            self._authorize(authorize)
            current,now = self._source(binding)
            if not _same_source(current,source):raise ReadRefreshUnavailable('source_changed')
            self._authorize(authorize)
            if not self._ready(credential,now) or not self._ready(credential,self._now()):
                raise ValueError()
            with self._condition:entry.credential = credential
            return credential
        except BaseException as error:
            with self._condition:
                if requested and entry.held is None:entry.held = 'refresh_uncertain'
                reason = entry.held or (error.reason if type(error) is ReadRefreshUnavailable else 'source')
            if isinstance(error,(KeyboardInterrupt,SystemExit)):raise
            raise ReadRefreshUnavailable(reason) from None
        finally:
            with self._condition:
                self._running.discard(fields)
                self._condition.notify_all()

    def load(self, binding, *, authorize):
        """Return an access-only snapshot after current authorization checks."""
        if not self._enabled:raise ReadRefreshUnavailable('disabled')
        fields = _binding(binding)
        deadline = time.monotonic()+self._wait
        while True:
            self._authorize(authorize)
            source,now = self._source(binding)
            self._authorize(authorize)
            key = self._key(fields,source)
            with self._condition:
                entry = self._entry(key)
                if entry.held:raise ReadRefreshUnavailable(entry.held)
                if self._ready(entry.credential,now):
                    credential = entry.credential
                    break
                if self._ready(source.credential,now):
                    entry.credential = credential = source.credential
                    break
                if fields in self._running:
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:raise ReadRefreshUnavailable('busy')
                    self._condition.wait(timeout=remaining)
                    continue
                self._running.add(fields)
            credential = self._refresh(binding,source,entry,authorize)
            break
        self._authorize(authorize)
        self.check_current(binding,credential)
        self._authorize(authorize)
        if not self._ready(credential,self._now()):raise ReadRefreshUnavailable('credential')
        return credential
