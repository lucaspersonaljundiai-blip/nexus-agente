import unittest
from datetime import datetime, timedelta, timezone

from scripts.v8_policy_expiry_watch import check, classify

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


class ClassifyTests(unittest.TestCase):
    def test_states(self):
        h = lambda x: NOW + timedelta(hours=x)
        self.assertEqual(classify(h(20), NOW), ('POLICY_VALID', 20.0))
        self.assertEqual(classify(h(5), NOW), ('POLICY_EXPIRES_SOON', 5.0))
        self.assertEqual(classify(h(-1), NOW), ('POLICY_EXPIRED', 0.0))
        self.assertEqual(classify(h(0), NOW), ('POLICY_EXPIRED', 0.0))
        self.assertEqual(classify(h(20), NOW, revoked=True), ('POLICY_REVOKED', None))
        self.assertEqual(classify(h(20), NOW, paused=True), ('POLICY_PAUSED', None))

    def test_check_never_raises_and_never_writes(self):
        lines = []
        out = check(lambda: 1 / 0, {}, log=lines.append)
        self.assertEqual(out, dict(status='POLICY_WATCH_UNAVAILABLE', hours_left=None, writes=0, provider_requests=0))
        self.assertEqual(lines, ['V8_POLICY_WATCH_UNAVAILABLE'])


if __name__ == '__main__':
    unittest.main()
