import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch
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


    def test_exact_warning_boundary_and_precedence(self):
        self.assertEqual(classify(NOW + timedelta(hours=6), NOW),
                         ('POLICY_EXPIRES_SOON', 6.0))
        self.assertEqual(classify(NOW + timedelta(hours=6, seconds=1), NOW),
                         ('POLICY_VALID', 6.0))
        self.assertEqual(classify(NOW, NOW, paused=True, revoked=True),
                         ('POLICY_REVOKED', None))

    def test_read_only_lookup_and_cleanup(self):
        from scripts import v8_policy_expiry_watch as watch
        scenarios = [
            ((NOW + timedelta(hours=5), False, False), 'POLICY_EXPIRES_SOON', 5.0),
            ((NOW, False, False), 'POLICY_EXPIRED', 0.0),
            ((NOW + timedelta(hours=5), True, False), 'POLICY_PAUSED', None),
            ((NOW + timedelta(hours=5), False, True), 'POLICY_REVOKED', None),
            (None, 'POLICY_MISSING', None),
        ]
        for row, status, hours in scenarios:
            with self.subTest(status=status):
                conn = MagicMock()
                cur = conn.cursor.return_value.__enter__.return_value
                cur.fetchone.return_value = row
                context = SimpleNamespace(locator=b'synthetic-policy-locator')
                with patch.object(watch, '_context', return_value=context), \
                     patch.object(watch, '_owner_identity') as owner, \
                     patch.object(watch, '_database_now', return_value=NOW):
                    logs = []
                    result = watch.check(lambda: conn, {}, log=logs.append)
                self.assertEqual(result, dict(status=status, hours_left=hours,
                                              writes=0, provider_requests=0))
                self.assertEqual(cur.execute.call_args_list, [
                    call('SET TRANSACTION READ ONLY'),
                    call('SELECT valid_until,paused,revoked FROM ' + watch.POLICY +
                         ' WHERE binding_hash=%s', (context.locator,)),
                ])
                owner.assert_called_once_with(cur)
                conn.commit.assert_not_called()
                conn.rollback.assert_called_once_with()
                conn.close.assert_called_once_with()
                self.assertEqual(logs, ['V8_' + status +
                    ('' if hours is None else '_%sH' % hours)])

    def test_lookup_error_still_rolls_back_and_closes(self):
        from scripts import v8_policy_expiry_watch as watch
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.execute.side_effect = RuntimeError('synthetic database error')
        with patch.object(watch, '_context',
                          return_value=SimpleNamespace(locator=b'synthetic-locator')):
            result = watch.check(lambda: conn, {}, log=lambda _: None)
        self.assertEqual(result['status'], 'POLICY_WATCH_UNAVAILABLE')
        conn.rollback.assert_called_once_with()
        conn.close.assert_called_once_with()
        conn.commit.assert_not_called()


    def test_rollback_failure_still_closes_connection(self):
        from scripts import v8_policy_expiry_watch as watch
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (NOW + timedelta(hours=5), False, False)
        conn.rollback.side_effect = RuntimeError('synthetic rollback error')
        with patch.object(watch, '_context', return_value=SimpleNamespace(locator=b'synthetic')), \
             patch.object(watch, '_owner_identity'), \
             patch.object(watch, '_database_now', return_value=NOW):
            result = watch.check(lambda: conn, {}, log=lambda _: None)
        self.assertEqual(result['status'], 'POLICY_WATCH_UNAVAILABLE')
        conn.close.assert_called_once_with()
        conn.commit.assert_not_called()

    def test_logging_failure_is_isolated(self):
        logger = MagicMock(side_effect=RuntimeError('synthetic logger error'))
        result = check(lambda: 1 / 0, {}, log=logger)
        self.assertEqual(result, dict(status='POLICY_WATCH_UNAVAILABLE',
                                      hours_left=None, writes=0, provider_requests=0))
        logger.assert_called_once()


if __name__ == '__main__':
    unittest.main()
