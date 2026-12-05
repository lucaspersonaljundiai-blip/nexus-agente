"""Spec docs/specs/limitacao-taxa-ingresso-v8.md (#350): default-off ingress guard.

Fakes only: no network, no database. Clock is injected; stdout is captured to
prove that logs carry fixed codes only.
"""
import contextlib
import hashlib
import hmac
import io
import json
import threading
import unittest

from scripts.v8_ingress_guard import IngressGuard, build_ingress_guard
from scripts.v8_session_wsgi import HOST, V8SessionApplication, V8SessionIngress

SECRET = b'a' * 32
KEY = b'd' * 32
PATIENT = '5511900000001'       # fictitious
OTHER = '5511900000002'         # fictitious


def packet(sender=PATIENT, mid='wamid.1', status=None):
    if status:
        value = {'statuses': [{'id': mid, 'recipient_id': sender, 'timestamp': '1', 'status': status}]}
    else:
        value = {'messages': [{'id': mid, 'from': sender, 'type': 'text', 'timestamp': '1',
                               'text': {'body': 'conteudo ficticio secreto'}}]}
    value.update(messaging_product='whatsapp', metadata={'phone_number_id': '1'})
    return json.dumps({'object': 'whatsapp_business_account',
                       'entry': [{'changes': [{'field': 'messages', 'value': value}]}]}).encode()


def sign(raw, secret=SECRET):
    return 'sha256=' + hmac.new(secret, raw, hashlib.sha256).hexdigest()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def fake_ingress(owner):
    """An exact V8SessionIngress instance (the app checks the exact type) whose
    receive() models an idempotent durable store without touching any store."""
    ingress = object.__new__(V8SessionIngress)
    ingress.receive = lambda raw, signature: _receive(owner, raw)
    return ingress


def _receive(owner, raw):
    with owner.lock:
        owner.receives += 1
        digest = hashlib.sha256(raw).digest()
        result = owner.result
        if result == 'ENQUEUED':
            if digest in owner.durable:
                return 'ALREADY_ENQUEUED'
            owner.durable.add(digest)
            owner.writes += 1
        return result


class Harness:
    def __init__(self, guard):
        self.lock = threading.Lock()
        self.factory_calls = self.receives = self.writes = 0
        self.durable, self.result = set(), 'ENQUEUED'
        self.app = V8SessionApplication(factory=self.factory, enabled=True, guard=guard)

    def factory(self):
        with self.lock:
            self.factory_calls += 1
        return fake_ingress(self)

    def post(self, raw, signature=None):
        environ = {'PATH_INFO': '/webhooks/whatsapp/v8', 'REQUEST_METHOD': 'POST',
                   'HTTP_HOST': HOST, 'wsgi.url_scheme': 'https', 'QUERY_STRING': '',
                   'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(raw)),
                   'HTTP_X_HUB_SIGNATURE_256': sign(raw) if signature is None else signature,
                   'wsgi.input': io.BytesIO(raw)}
        out = {}

        def start(status, headers):
            out.update(status=status, headers=dict(headers))
        out['body'] = b''.join(self.app(environ, start))
        return out


def guard(clock, **kw):
    return IngressGuard(app_secret=SECRET, digest_key=KEY, clock=clock, **kw)


class FlagTests(unittest.TestCase):
    def test_default_off(self):
        self.assertIsNone(build_ingress_guard({}, app_secret=SECRET, digest_key=KEY))
        self.assertIsNone(build_ingress_guard({'NEXUS_V8_INGRESS_GUARD_ENABLED': 'yes'},
                                              app_secret=SECRET, digest_key=KEY))
        self.assertIsInstance(build_ingress_guard({'NEXUS_V8_INGRESS_GUARD_ENABLED': 'YES'},
                                                  app_secret=SECRET, digest_key=KEY), IngressGuard)

    def test_a1_without_guard_invalid_signature_still_reaches_factory(self):
        # Unchanged legacy behaviour: the ingress itself rejects the signature.
        h = Harness(None)
        raw = packet()
        h.post(raw, signature='sha256=' + '0' * 64)
        self.assertEqual(h.factory_calls, 1)

    def test_invalid_limit_env_fails_closed(self):
        with self.assertRaises(ValueError):
            build_ingress_guard({'NEXUS_V8_INGRESS_GUARD_ENABLED': 'YES',
                                 'NEXUS_V8_INGRESS_SENDER_BURST': '0'}, app_secret=SECRET, digest_key=KEY)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.h = Harness(guard(self.clock))

    def test_a2_invalid_signatures_never_reach_factory(self):
        raw = packet()
        bad = 'sha256=' + hmac.new(b'x' * 32, raw, hashlib.sha256).hexdigest()
        with contextlib.redirect_stdout(io.StringIO()):
            statuses = [self.h.post(raw, signature=bad)['status'] for _ in range(500)]
        self.assertEqual(statuses, ['403 Forbidden'] * 500)
        self.assertEqual(self.h.factory_calls, 0)

    def test_a3_flood_logs_are_bounded_and_summarised(self):
        raw = packet()
        bad = 'sha256=' + '1' * 64
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for _ in range(500):
                self.h.post(raw, signature=bad)
            self.clock.t += 61
            self.h.post(raw, signature=bad)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines.count('V8_INGRESS_DENIED_AUTH'), 11)
        self.assertIn('V8_INGRESS_GUARD_SUPPRESSED_490', lines)
        self.assertEqual(len(lines), 12)

    def test_a4_committed_replay_is_answered_without_factory(self):
        raw = packet()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            first = self.h.post(raw)
            second = self.h.post(raw)
        self.assertEqual((first['status'], second['status']), ('200 OK', '200 OK'))
        self.assertEqual(second['body'], b'EVENT_COMMITTED')
        self.assertEqual(self.h.factory_calls, 1)
        self.assertIn('V8_INGRESS_REPLAY_CACHED', out.getvalue().splitlines())
        # Expires after the TTL: the durable store is asked again.
        self.clock.t += 901
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.post(raw)
        self.assertEqual(self.h.factory_calls, 2)

    def test_a4_uncommitted_is_never_cached(self):
        raw = packet()
        for result in ('NOT_COMMITTED', 'DROPPED_INVALID'):
            self.h.result = result
            with contextlib.redirect_stdout(io.StringIO()):
                self.h.post(raw)
                self.h.post(raw)
        self.assertEqual(self.h.factory_calls, 4)
        self.h.result = 'ENQUEUED'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.h.post(raw)['status'], '200 OK')
        self.assertEqual(self.h.writes, 1)

    def test_a5_sender_bucket(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            results = [self.h.post(packet(mid='wamid.%d' % i)) for i in range(31)]
        self.assertEqual([r['status'] for r in results[:30]], ['200 OK'] * 30)
        limited = results[30]
        self.assertEqual(limited['status'], '503 Service Unavailable')
        self.assertEqual(limited['body'], b'NOT_COMMITTED')
        self.assertEqual(limited['headers'].get('Retry-After'), '60')
        self.assertEqual(self.h.factory_calls, 30)
        self.assertIn('V8_INGRESS_RATE_LIMITED_SENDER', out.getvalue().splitlines())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.h.post(packet(sender=OTHER, mid='wamid.o'))['status'], '200 OK')
            self.clock.t += 60
            self.assertEqual(self.h.post(packet(mid='wamid.late'))['status'], '200 OK')

    def test_a5_limited_message_is_retried_successfully_later(self):
        with contextlib.redirect_stdout(io.StringIO()):
            for i in range(30):
                self.h.post(packet(mid='wamid.%d' % i))
            retry = packet(mid='wamid.retry')
            self.assertEqual(self.h.post(retry)['status'], '503 Service Unavailable')
            self.clock.t += 2
            self.assertEqual(self.h.post(retry)['status'], '200 OK')
        self.assertEqual(self.h.writes, 31)

    def test_a6_status_uses_separate_global_bucket(self):
        h = Harness(guard(self.clock, status_burst=3, status_per_minute=3))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            for i in range(30):
                h.post(packet(mid='wamid.%d' % i))
            statuses = [h.post(packet(mid='wamid.s%d' % i, status='delivered'))['status'] for i in range(4)]
        self.assertEqual(statuses, ['200 OK'] * 3 + ['503 Service Unavailable'])
        self.assertIn('V8_INGRESS_RATE_LIMITED_STATUS', out.getvalue().splitlines())

    def test_a7_concurrent_replays(self):
        raw = packet()
        errors, statuses = [], []

        def worker():
            try:
                for _ in range(100):
                    statuses.append(self.h.post(raw)['status'])
            except Exception as error:      # pragma: no cover - reported below
                errors.append(error)
        with contextlib.redirect_stdout(io.StringIO()):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])
        self.assertEqual(set(statuses), {'200 OK'})
        self.assertEqual(self.h.writes, 1)

    def test_a8_logs_have_no_content(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.post(packet(), signature='sha256=' + '2' * 64)
            for i in range(32):
                self.h.post(packet(mid='wamid.%d' % i))
            self.h.post(packet(mid='wamid.0'))
        text = out.getvalue()
        for secret in (PATIENT, 'conteudo', 'wamid', 'sha256'):
            self.assertNotIn(secret, text)
        for line in text.splitlines():
            self.assertRegex(line, r'^V8_[A-Z0-9_]+$')


if __name__ == '__main__':
    unittest.main()
