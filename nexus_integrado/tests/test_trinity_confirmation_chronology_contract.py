import unittest
from datetime import datetime, timedelta, timezone
from trinity_confirmation_chronology_contract import check_confirmation_chronology

T = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)


class ChronologyContractTests(unittest.TestCase):
    def packet(self, **overrides):
        data = dict(offer_issued_at=T, offer_expires_at=T + timedelta(minutes=10),
                    event_timestamp=T + timedelta(minutes=1), received_at=T + timedelta(minutes=2))
        data.update(overrides)
        return data

    def test_valid_offer_bound_event(self):
        self.assertIsNone(check_confirmation_chronology(**self.packet()))

    def test_old_event_delivered_during_offer(self):
        with self.assertRaisesRegex(ValueError, 'before offer'):
            check_confirmation_chronology(**self.packet(event_timestamp=T - timedelta(minutes=1)))

    def test_receipt_after_expiry(self):
        with self.assertRaisesRegex(ValueError, 'expired'):
            check_confirmation_chronology(**self.packet(received_at=T + timedelta(minutes=11)))

    def test_event_after_expiry(self):
        with self.assertRaisesRegex(ValueError, 'expired'):
            check_confirmation_chronology(**self.packet(event_timestamp=T + timedelta(minutes=11), received_at=T + timedelta(minutes=12)))

    def test_reversed_receipt(self):
        with self.assertRaisesRegex(ValueError, 'predates'):
            check_confirmation_chronology(**self.packet(received_at=T))

    def test_zero_width_offer(self):
        with self.assertRaisesRegex(ValueError, 'invalid offer'):
            check_confirmation_chronology(**self.packet(offer_expires_at=T))

    def test_naive_timestamp_rejected(self):
        with self.assertRaisesRegex(ValueError, 'timezone-aware'):
            check_confirmation_chronology(**self.packet(event_timestamp=T.replace(tzinfo=None)))

    def test_string_timestamp_rejected(self):
        with self.assertRaisesRegex(ValueError, 'timezone-aware'):
            check_confirmation_chronology(**self.packet(event_timestamp=T.isoformat()))


if __name__ == '__main__':
    unittest.main()
