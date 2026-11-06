"""Local QA only: existing real provider/journal over disposable SQLite.

Google READ/GET/POST are injected fakes; no Meta send, real DB or network.
This checks an observed external conflict and records the READ-to-POST race.
It does not certify PostgreSQL locking, external Google behavior or delivery.
"""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

import nexus_adaptacao.google_service_scram_pg
import test_family_supervised_renewal as fixture
from nexus_adaptacao.family_calendar_provider_pg import ProviderUnavailable


class ExternalCalendarRaceQA(unittest.TestCase):
    def setUp(self):
        self.network_guards = []
        for target in (
            'socket.create_connection',
            'socket.socket.connect',
            'socket.socket.connect_ex',
            'nexus_adaptacao.google_service_scram_pg.connect_service',
        ):
            guard = patch(target, side_effect=AssertionError('real I/O forbidden in local QA'))
            self.network_guards.append(guard.start())
            self.addCleanup(guard.stop)
        self.case = fixture.Tests('runTest')
        self.case.setUp()
        self.evidence = {}
        self.addCleanup(self.cleanup_fixture)

    def cleanup_fixture(self):
        path = self.case.f.path
        self.case.doCleanups()
        self.assertFalse(path.exists(), 'temporary SQLite fixture was not removed')
        attempts = sum(mock.call_count for mock in self.network_guards)
        self.assertEqual(attempts, 0, 'a real network/database connection was attempted')
        print(json.dumps({
            'case': self._testMethodName,
            **self.evidence,
            'temporary_database_removed': True,
            'real_connection_attempts': attempts,
            'real_meta_sends': 0,
        }, sort_keys=True), flush=True)

    def test_a_external_event_before_decisive_read_blocks_confirmation(self):
        c = self.case
        c.calls.clear()
        c.f.now += timedelta(seconds=1)
        c.busy = True
        evidence_id = c.renew()
        self.assertEqual(len(evidence_id), 64)
        self.assertEqual(c.calls, ['READ'])
        with self.assertRaises(ProviderUnavailable):
            c.stage()
        self.assertEqual(c.state(), (None, None))
        self.assertIsNone(c.external)
        self.assertEqual(c.calls.count('POST'), 0)
        self.evidence = {
            'decisive_read_calls': 1,
            'external_conflict_in_read': True,
            'calendar_post_calls': 0,
            'journal_created': False,
            'patient_confirmation_queued': False,
            'trace': c.calls,
        }

    def test_b_external_event_after_read_is_not_an_atomic_calendar_lock(self):
        c = self.case
        c.calls.clear()
        c.f.now += timedelta(seconds=1)
        c.renew()
        binding = c.stage()
        self.assertEqual(c.calls, ['READ'])
        self.assertEqual(c.state()[1], ('none', ''))
        original_factory = c.adapter._candidate
        observed = []

        def factory(stored_binding, prewrite):
            candidate = original_factory(stored_binding, prewrite)
            transport = candidate.transport

            def transport_with_external_race(request):
                if request.method == 'GET':
                    # A different external event now occupies the same slot.
                    # It is not the NEXUS event ID looked up by this GET.
                    c.busy = True
                    c.calls.append('EXTERNAL_BUSY_AFTER_READ')
                if request.method == 'POST':
                    self.assertTrue(c.busy)
                    self.assertEqual(c.state(), (('attempted',), ('none', '')))
                    self.assertEqual(c.calls.count('READ'), 1)
                    observed.append('no_confirmation_before_post')
                return transport(request)

            candidate.transport = transport_with_external_race
            return candidate

        c.adapter._candidate = factory
        result = c.worker.run_once(clinic_id='nexus-piloto', operation_id=binding.intent.operation_id)
        self.assertEqual((result.state, result.confirmation_queued), ('applied', True))
        self.assertEqual(c.state()[0], ('applied',))
        self.assertEqual(c.state()[1][0], 'queued')
        self.assertEqual(observed, ['no_confirmation_before_post'])
        self.assertEqual(c.calls, ['READ', 'EXTERNAL_BUSY_AFTER_READ', 'GET', 'POST'])
        self.assertEqual(c.external['id'], binding.intent.event_id)
        self.evidence = {
            'decisive_read_calls': 1,
            'external_conflict_after_read': True,
            'calendar_post_calls': 1,
            'post_response': 'simulated_201',
            'patient_confirmation_before_post': False,
            'patient_confirmation_queued_after_201': True,
            'journal_state': result.state,
            'atomic_external_occupancy_guarantee': False,
            'trace': c.calls,
        }


if __name__ == '__main__':
    unittest.main(verbosity=2)
