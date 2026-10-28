"""Standalone safety regressions for the published synthetic fixture; no sends."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from pilot_fixture_contract import validate_pilot_fixture

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'pilot_flow_20261024.json'


class PilotFixtureContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = json.loads(FIXTURE.read_text(encoding='utf-8'))

    def modified(self):
        return deepcopy(self.original)

    def test_published_fixture_is_valid(self):
        self.assertIsNone(validate_pilot_fixture(self.original))

    def test_rejects_non_synthetic_marker(self):
        f = self.modified()
        f['synthetic_only'] = False
        with self.assertRaisesRegex(ValueError, 'synthetic-only'):
            validate_pilot_fixture(f)

    def test_rejects_policy_claim_drift(self):
        f = self.modified()
        f['policy']['max_automatic_moves_per_chain'] = 3
        with self.assertRaisesRegex(ValueError, 'policy differs'):
            validate_pilot_fixture(f)

    def test_rejects_superseded_twenty_minute_offer_policy(self):
        f = self.modified()
        f['policy']['offer_ttl_minutes'] = 20
        with self.assertRaisesRegex(ValueError, 'policy differs'):
            validate_pilot_fixture(f)

    def test_rejects_missing_or_duplicate_role(self):
        f = self.modified()
        f['patients'][3]['token'] = 'ana'
        with self.assertRaisesRegex(ValueError, 'patient role'):
            validate_pilot_fixture(f)

    def test_rejects_occupied_waitlist_slot(self):
        f = self.modified()
        f['patients'][3]['initial_slot'] = 'H3'
        with self.assertRaisesRegex(ValueError, 'initial synthetic'):
            validate_pilot_fixture(f)

    def test_rejects_overlapping_slots(self):
        f = self.modified()
        f['slots'][1]['start'] = f['slots'][0]['start']
        f['slots'][1]['end'] = f['slots'][0]['end']
        with self.assertRaisesRegex(ValueError, 'disjoint'):
            validate_pilot_fixture(f)

    def test_rejects_invalid_local_time_offset(self):
        f = self.modified()
        f['slots'][0]['start'] = '2031-05-02T10:00:00+00:00'
        with self.assertRaisesRegex(ValueError, 'offset disagrees'):
            validate_pilot_fixture(f)

    def test_rejects_slot_before_test_clock(self):
        f = self.modified()
        f['now'] = '2031-05-02T10:15:00-03:00'
        with self.assertRaisesRegex(ValueError, 'future'):
            validate_pilot_fixture(f)

    def test_rejects_wrong_service_duration(self):
        f = self.modified()
        f['service']['duration_minutes'] = 45
        with self.assertRaisesRegex(ValueError, '30-minute'):
            validate_pilot_fixture(f)


if __name__ == '__main__':
    unittest.main()
