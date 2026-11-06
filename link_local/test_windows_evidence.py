"""Synthetic snapshot tests; they never assert access to a Windows PC."""
import copy
import unittest
from datetime import datetime, timezone
from link_local.windows_evidence import evaluate

NOW = datetime(2026, 11, 5, 21, 0, tzinfo=timezone.utc)
ROOT = r'C:\Users\Pilot\AppData\Local\NEXUS\Link'
SID = 'S-1-5-21-123-456-789-1001'


def fixture():
    def task(module):
        return {'exists': True, 'state': 'Ready', 'enabled': True, 'action_count': 1,
                'action': {'execute': ROOT + r'\.venv\Scripts\python.exe',
                           'arguments': '-E -s -m link_local.installed_runtime ' +
                                        ('server' if module == 'link_local.server' else 'health'),
                           'working_directory': ROOT},
                'principal': {'sid': SID, 'logon_type': 'InteractiveToken',
                              'run_level': 'LeastPrivilege'},
                'last_run_at_utc': '2026-11-05T20:10:00Z', 'last_result': 0, 'triggers': []}
    server, health = task('link_local.server'), task('link_local.heartbeat')
    server.update(state='Running', triggers=[{'kind': 'LogonTrigger', 'enabled': True, 'user_sid': SID}])
    health['triggers'] = [{'kind': 'TimeTrigger', 'enabled': True, 'interval': 'PT1H'}]
    return {'schema_version': 1, 'source': 'link_windows_collector', 'platform': 'Windows',
            'collected_at_utc': '2026-11-05T20:59:50Z', 'install_root': ROOT, 'current_user_sid': SID,
            'installed_at_utc': '2026-11-05T19:00:00Z', 'boot_at_utc': '2026-11-05T20:00:00Z',
            'tasks': {'server': server, 'health': health},
            'listeners': [{'address': '127.0.0.1', 'port': 8765,
                           'executable': ROOT + r'\.venv\Scripts\python.exe'}],
            'live_probe': {'status': 'broker_reachable'}}


class WindowsEvidenceTests(unittest.TestCase):
    def report(self, data):
        return evaluate(data, now=NOW)

    def test_complete_transport_never_implies_real_agents_or_complete_mission(self):
        result = self.report(fixture())
        self.assertTrue(result['transport_operational_evidence'])
        self.assertFalse(result['mission_complete'])
        self.assertEqual(result['gates']['real_agents']['status'], 'pending')

    def test_hourly_trigger_required_even_when_task_is_enabled(self):
        f = fixture(); f['tasks']['health']['triggers'] = []
        r = self.report(f)
        self.assertEqual(r['gates']['hourly_configuration']['status'], 'fail')
        self.assertFalse(r['transport_operational_evidence'])

    def test_manual_ping_cannot_replace_scheduler_execution(self):
        f = fixture(); f['tasks']['health']['last_run_at_utc'] = '1999-11-30T00:00:00Z'
        self.assertEqual(self.report(f)['gates']['scheduled_health_execution']['status'], 'pending')

    def test_failed_scheduler_run_is_not_pass(self):
        f = fixture(); f['tasks']['health']['last_result'] = 1
        self.assertEqual(self.report(f)['gates']['scheduled_health_execution']['status'], 'pending')

    def test_boot_before_install_is_not_reboot_proof(self):
        f = fixture(); f['boot_at_utc'] = '2026-11-05T18:00:00Z'
        self.assertEqual(self.report(f)['gates']['reboot_recovery']['status'], 'pending')

    def test_wrong_health_owner_or_command_is_rejected(self):
        for key, value in [('execute', r'C:\Other\python.exe'), ('arguments', '-m other'),
                           ('working_directory', r'C:\Other')]:
            with self.subTest(key=key):
                f = fixture(); f['tasks']['health']['action'][key] = value
                self.assertEqual(self.report(f)['gates']['health_task_identity']['status'], 'fail')
        f = fixture(); f['tasks']['health']['principal']['sid'] = 'S-1-5-18'
        self.assertEqual(self.report(f)['gates']['health_task_identity']['status'], 'fail')

    def test_privilege_and_multiple_actions_rejected(self):
        f = fixture(); f['tasks']['server']['principal']['run_level'] = 'HighestAvailable'
        self.assertEqual(self.report(f)['gates']['server_task_identity']['status'], 'fail')
        f = fixture(); f['tasks']['health']['action_count'] = 2
        self.assertEqual(self.report(f)['gates']['health_task_identity']['status'], 'fail')

    def test_unrelated_or_public_listener_cannot_confirm_broker(self):
        f = fixture(); f['listeners'][0]['address'] = '0.0.0.0'
        self.assertEqual(self.report(f)['gates']['local_broker']['status'], 'fail')
        f = fixture(); f['listeners'][0]['executable'] = r'C:\other.exe'
        self.assertEqual(self.report(f)['gates']['local_broker']['status'], 'fail')

    def test_stale_or_non_windows_snapshot_never_operational(self):
        for key, value in [('platform', 'Linux'), ('collected_at_utc', '2026-11-05T10:00:00Z'),
                           ('source', 'test_fixture')]:
            with self.subTest(key=key):
                f = fixture(); f[key] = value
                self.assertFalse(self.report(f)['transport_operational_evidence'])

    def test_malformed_snapshot_fails_closed(self):
        for data in [None, [], {}, {'tasks': {'server': []}}, {'tasks': 'bad'},
                     {'collected_at_utc': 'tomorrow'}]:
            with self.subTest(data=data):
                self.assertFalse(self.report(data)['transport_operational_evidence'])

    def test_future_installation_or_scheduler_time_rejected(self):
        for target in ('installed_at_utc', 'scheduled'):
            f = fixture()
            if target == 'scheduled':
                f['tasks']['health']['last_run_at_utc'] = '2027-01-01T00:00:00Z'
            else:
                f[target] = '2027-01-01T00:00:00Z'
            self.assertFalse(self.report(f)['transport_operational_evidence'])

    def test_claimed_online_names_do_not_attest_identity(self):
        f = fixture(); f['agents'] = [{'name': n, 'verified': True} for n in ['Skynet','Analista']]
        f['mission_complete'] = True
        self.assertFalse(self.report(f)['mission_complete'])


if __name__ == '__main__':
    unittest.main()
