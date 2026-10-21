"""End-to-end restart and idempotency dry-run, all fake data."""
import tempfile
import unittest
from pathlib import Path
from test_cascade import NOW
from demo_outbox_recovery import run

class OutboxRecoveryDemonstrationTests(unittest.TestCase):
    def test_lost_ack_after_fake_acceptance_does_not_duplicate_fake_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=run(Path(tmp),NOW)
            self.assertTrue(result['no_real_messages_sent'])
            self.assertEqual(result['fake_transport_requests'],2)
            self.assertEqual(result['fake_transport_unique_acceptances'],1)
            self.assertEqual(result['attempts'],3)
            self.assertEqual(result['status'],{'handed_off':1})

if __name__=='__main__':unittest.main()
