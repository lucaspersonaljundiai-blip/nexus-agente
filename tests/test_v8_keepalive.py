import threading
import unittest

from scripts import v8_keepalive as K


class KeepAliveTests(unittest.TestCase):
    def test_only_plain_https_render_urls_are_accepted(self):
        for url in ('https://nexus-v6-standby-teste.onrender.com', 'https://nexus-v6-standby-teste.onrender.com/'):
            self.assertTrue(K.valid_url(url), url)
        for url in (None, 1, '', 'http://x.onrender.com', 'https://evil.com', 'https://x.onrender.com.evil.com',
                'https://u:p@x.onrender.com', 'https://x.onrender.com:8443', 'https://x.onrender.com/?a=1',
                'https://x.onrender.com/path', 'https://x.onrender.com/#f', 'x' * 300):
            self.assertFalse(K.valid_url(url), url)

    def test_ping_sends_no_data_and_swallows_failures(self):
        seen = []
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def ok(request, timeout): seen.append((request.full_url, request.get_method(), request.data, timeout)); return Resp()
        def boom(request, timeout): raise OSError('asleep')
        self.assertTrue(K.ping('https://a.onrender.com', ok))
        self.assertEqual(seen, [('https://a.onrender.com', 'GET', None, K.TIMEOUT_SECONDS)])
        self.assertFalse(K.ping('https://a.onrender.com', boom))
        self.assertFalse(K.ping('https://evil.com', ok))
        self.assertEqual(len(seen), 1)

    def test_start_requires_a_valid_url_and_stops_with_the_event(self):
        stop = threading.Event()
        self.assertIsNone(K.start(stop, {}))
        self.assertIsNone(K.start(stop, {'NEXUS_V8_KEEPALIVE_URL': 'https://evil.com'}))
        hit = threading.Event()
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def opener(request, timeout): hit.set(); return Resp()
        thread = K.start(stop, {'NEXUS_V8_KEEPALIVE_URL': 'https://a.onrender.com'}, opener=opener, interval=0.01)
        self.assertTrue(hit.wait(2))
        stop.set(); thread.join(2)
        self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
