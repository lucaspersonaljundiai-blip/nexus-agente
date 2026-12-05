"""Default-off abuse guard for the public V8 webhook receiver (spec #350).

Everything is in process memory behind one lock (the receiver runs one
gunicorn worker with two threads). Losing this state on restart only falls
back to the unguarded behaviour; it never acknowledges an uncommitted event.
No phone number, body or signature is stored or logged: senders are keyed by
an HMAC under the private digest key, replays by SHA-256 of the signed bytes.
"""
from collections import OrderedDict
import hashlib
import hmac
import json
import re
import threading
import time


class _Bucket:
    __slots__ = ('tokens', 'stamp')

    def __init__(self, tokens, stamp):
        self.tokens, self.stamp = tokens, stamp


class IngressGuard:
    def __init__(self, *, app_secret, digest_key, clock=time.monotonic,
                 sender_burst=30, sender_per_minute=30, status_burst=600, status_per_minute=600,
                 log_limit=10, log_window=60.0, cache_max=4096, cache_ttl=900.0, sender_max=4096):
        if (type(app_secret) is not bytes or not 32 <= len(app_secret) <= 8192
                or type(digest_key) is not bytes or len(digest_key) != 32 or not callable(clock)):
            raise PermissionError('Private ingress guard keys required')
        for value in (sender_burst, sender_per_minute, status_burst, status_per_minute,
                      log_limit, cache_max, sender_max):
            if type(value) is not int or value < 1:
                raise ValueError('Guard limits must be positive integers')
        self.secret, self.key, self.clock = app_secret, digest_key, clock
        self.sender_burst, self.sender_rate = sender_burst, sender_per_minute / 60.0
        self.status_burst, self.status_rate = status_burst, status_per_minute / 60.0
        self.log_limit, self.log_window = log_limit, float(log_window)
        self.cache_max, self.cache_ttl, self.sender_max = cache_max, float(cache_ttl), sender_max
        self.lock = threading.Lock()
        self.committed = OrderedDict()          # sha256(raw) -> expiry
        self.senders = OrderedDict()            # hmac(sender) -> _Bucket
        self.status = _Bucket(float(status_burst), clock())
        self.window_start, self.window_logged, self.window_suppressed = clock(), 0, 0

    # G1 -----------------------------------------------------------------
    def signature_valid(self, raw, signature):
        if type(raw) is not bytes or type(signature) is not str:
            return False
        if re.fullmatch(r'sha256=[0-9a-f]{64}', signature) is None:
            return False
        expected = 'sha256=' + hmac.new(self.secret, raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    # G2 -----------------------------------------------------------------
    def rejection_log_lines(self, code):
        """Return the fixed log lines to print for one rejection (possibly none)."""
        lines = []
        with self.lock:
            now = self.clock()
            if now - self.window_start >= self.log_window:
                if self.window_suppressed:
                    lines.append('V8_INGRESS_GUARD_SUPPRESSED_%d' % self.window_suppressed)
                self.window_start, self.window_logged, self.window_suppressed = now, 0, 0
            if self.window_logged < self.log_limit:
                self.window_logged += 1
                lines.append(code)
            else:
                self.window_suppressed += 1
        return lines

    # G3 -----------------------------------------------------------------
    def _expire(self, now):
        while self.committed:
            digest, expiry = next(iter(self.committed.items()))
            if expiry > now:
                break
            self.committed.popitem(last=False)

    def already_committed(self, raw):
        digest = hashlib.sha256(raw).digest()
        with self.lock:
            now = self.clock()
            self._expire(now)
            return digest in self.committed

    def remember_committed(self, raw):
        digest = hashlib.sha256(raw).digest()
        with self.lock:
            now = self.clock()
            self._expire(now)
            self.committed.pop(digest, None)
            self.committed[digest] = now + self.cache_ttl
            while len(self.committed) > self.cache_max:
                self.committed.popitem(last=False)

    # G4 -----------------------------------------------------------------
    @staticmethod
    def _classify(raw):
        """('STATUS', None) | ('MESSAGE', sender) | (None, None) when unparseable."""
        try:
            value = json.loads(raw)['entry'][0]['changes'][0]['value']
            if value.get('statuses'):
                return 'STATUS', None
            sender = value['messages'][0]['from']
            if type(sender) is str and re.fullmatch(r'[0-9]{6,20}', sender):
                return 'MESSAGE', sender
        except Exception:
            pass
        return None, None

    def _take(self, bucket, burst, rate, now):
        bucket.tokens = min(float(burst), bucket.tokens + (now - bucket.stamp) * rate)
        bucket.stamp = now
        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return True
        return False

    def admit(self, raw):
        """None when admitted, else 'SENDER' or 'STATUS' (caller answers 503)."""
        kind, sender = self._classify(raw)
        if kind is None:
            return None       # the authenticated parser downstream decides
        with self.lock:
            now = self.clock()
            if kind == 'STATUS':
                return None if self._take(self.status, self.status_burst, self.status_rate, now) else 'STATUS'
            ident = hmac.new(self.key, b'v8-ingress-guard:' + sender.encode('ascii'),
                             hashlib.sha256).digest()
            bucket = self.senders.pop(ident, None) or _Bucket(float(self.sender_burst), now)
            self.senders[ident] = bucket
            while len(self.senders) > self.sender_max:
                self.senders.popitem(last=False)
            return None if self._take(bucket, self.sender_burst, self.sender_rate, now) else 'SENDER'


def _int(env, name, default):
    value = env.get(name)
    if value is None or value == '':
        return default
    if re.fullmatch(r'[1-9][0-9]{0,6}', value) is None:
        raise ValueError('Invalid guard limit')
    return int(value)


def build_ingress_guard(env, *, app_secret, digest_key):
    """None unless NEXUS_V8_INGRESS_GUARD_ENABLED is exactly YES (default off)."""
    if env.get('NEXUS_V8_INGRESS_GUARD_ENABLED') != 'YES':
        return None
    return IngressGuard(app_secret=app_secret, digest_key=digest_key,
        sender_burst=_int(env, 'NEXUS_V8_INGRESS_SENDER_BURST', 30),
        sender_per_minute=_int(env, 'NEXUS_V8_INGRESS_SENDER_PER_MINUTE', 30),
        status_burst=_int(env, 'NEXUS_V8_INGRESS_STATUS_BURST', 600),
        status_per_minute=_int(env, 'NEXUS_V8_INGRESS_STATUS_PER_MINUTE', 600))
