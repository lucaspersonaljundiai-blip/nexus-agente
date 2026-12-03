"""Passive probe contract: read-only, no content leaks, alerts on stuck traffic."""
from datetime import datetime, timedelta, timezone
import io
import json
import unittest

from scripts import v8_probe as probe

NOW = datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc)
URL = 'https://nexus-v6-standby-teste.onrender.com/healthz'


class Clock:
    def __init__(self, step=0):
        self.t, self.step = NOW, step

    def __call__(self):
        value = self.t
        self.t += timedelta(seconds=self.step)
        return value


def healthy_query(sql, params):
    return (0, 0)


class ProbeTest(unittest.TestCase):
    def test_everything_healthy_is_ok(self):
        report = probe.run(query=healthy_query, fetch=lambda u, t: 200, health_url=URL, clock=Clock())
        self.assertEqual((report['status'], report['failed']), ('OK', []))

    def test_dead_or_sleeping_receptor_alerts(self):
        def down(url, timeout):
            raise OSError('timeout')
        report = probe.run(query=healthy_query, fetch=down, health_url=URL, clock=Clock())
        self.assertEqual((report['status'], report['failed']), ('ALERT', ['RECEPTOR_HEALTH']))
        report = probe.run(query=healthy_query, fetch=lambda u, t: 503, health_url=URL, clock=Clock())
        self.assertEqual(report['findings'][0]['detail'], 'http_503')

    def test_slow_ok_is_flagged_as_cold_start_but_not_failed(self):
        finding = probe.check_health(lambda u, t: 200, URL, clock=Clock(step=30))
        self.assertTrue(finding['ok'] and finding['cold_start_suspected'])

    def test_stuck_inbox_and_outbox_alert_with_counts_only(self):
        def query(sql, params):
            return (2, 300.0) if 'v8_session_inbox' in sql else (1, 90)
        report = probe.run(query=query, fetch=lambda u, t: 200, health_url=URL, clock=Clock())
        self.assertEqual(report['failed'], ['STUCK_INBOX', 'STUCK_OUTBOX'])
        self.assertEqual(report['findings'][1]['count'], 2)
        self.assertEqual(report['findings'][2]['oldest_seconds'], 90)

    def test_query_failure_is_a_finding_not_a_crash(self):
        def broken(sql, params):
            raise RuntimeError('db closed')
        report = probe.run(query=broken, fetch=lambda u, t: 200, health_url=URL, clock=Clock())
        self.assertEqual(report['failed'], ['STUCK_INBOX', 'STUCK_OUTBOX'])
        self.assertNotIn('db closed', json.dumps(report))

    def test_queries_are_read_only_aggregates_without_content_columns(self):
        for sql in (probe.STUCK_INBOX_SQL, probe.STUCK_OUTBOX_SQL):
            lowered = sql.lower()
            self.assertTrue(lowered.startswith('select count(*)'))
            for forbidden in ('insert', 'update', 'delete', 'raw', 'signature', 'payload', 'phone'):
                self.assertNotIn(forbidden, lowered.replace('v8_session_', ''))

    def test_health_url_must_be_an_onrender_healthz(self):
        for bad in ('http://x.onrender.com/healthz', 'https://evil.example/healthz',
                    'https://a.onrender.com/other', None):
            self.assertFalse(probe.check_health(lambda u, t: 200, bad)['ok'])

    def test_issue_comment_has_no_content_and_marks_status(self):
        report = probe.run(query=lambda s, p: (1, 120), fetch=lambda u, t: 200, health_url=URL, clock=Clock())
        text = probe.render_issue_comment(report)
        self.assertIn('ALERT', text)
        self.assertIn('STUCK_INBOX: FAIL', text)
        self.assertNotIn('+55', text)

    def test_module_never_sends_messages(self):
        source = open(probe.__file__, encoding='utf-8').read().lower()
        for forbidden in ('graph.facebook', '/messages', 'post(', 'method=', 'data=', 'requests.', 'sendall'):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
