"""Focused offline checks; these do not prove delivery or real authentication."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from analyst.task_interface import AnalystTask, load_profile, prepare_event
from link import task_queue, worker_contract
from link.worker_contract import (ContractError, Lease, WorkerEvent, apply_event,
                                  decode_worker_event)

# Reuse the existing TEST-ONLY ledger. Its prototype imports are top-level;
# aliases preserve the same module identities without editing LINK files.
with patch.dict(sys.modules, {"task_queue": task_queue, "worker_contract": worker_contract}):
    from link.test_worker_contract import SQLiteFixture


class AnalystInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.profile = load_profile()
        self.task = AnalystTask("github:owner/repo:113", "review_evidence", "1.0.0")
        self.lease = Lease(self.task.task_id, self.profile.agent_id, 3, 1100)

    def prepare(self, **changes):
        args = dict(profile=self.profile, task=self.task, lease=self.lease,
                    verified_agent_id=self.profile.agent_id,
                    authorized_task_ids=frozenset([self.task.task_id]),
                    event_id="analyst-event-1", timestamp=1000, status="running")
        args.update(changes)
        return prepare_event(**args)

    def test_reuses_contract_without_fabricating_lease_or_receipt(self):
        event = self.prepare()
        self.assertIsInstance(event, WorkerEvent)
        self.assertEqual((event.task_id, event.agent_id, event.attempt, event.lease_until),
                         (self.lease.task_id, self.lease.agent_id, 3, 1100))
        self.assertEqual(self.prepare(), event)
        self.assertEqual(self.lease.status, "claimed")

    def test_mismatched_identity_is_rejected(self):
        for changes in ({"verified_agent_id": "other"},
                        {"lease": replace(self.lease, agent_id="other")}):
            with self.subTest(changes=changes), self.assertRaisesRegex(
                    ContractError, "^analyst_identity_mismatch$"):
                self.prepare(**changes)

    def test_delegated_task_and_activity_scope(self):
        for changes in ({"authorized_task_ids": frozenset()},
                        {"task": replace(self.task, task_id="other")},
                        {"task": replace(self.task, activity="send_campaign")}):
            with self.subTest(changes=changes), self.assertRaisesRegex(
                    ContractError, "^analyst_scope_denied$"):
                self.prepare(**changes)

    def test_instruction_version_must_match(self):
        with self.assertRaisesRegex(ContractError, "^analyst_version_mismatch$"):
            self.prepare(task=replace(self.task, instruction_version="2.0.0"))

    def test_profile_cannot_expand_activity_or_unknown_instruction_version(self):
        for changes in ({"allowed_activities": ("send_campaign",)},
                        {"instruction_version": "2.0.0"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(
                    ContractError, "^invalid_analyst_profile$"):
                replace(self.profile, **changes)

    def test_profile_schema_version_rejects_boolean_and_float(self):
        path = Path(__file__).with_name("identity.v1.json")
        data = json.loads(path.read_text("utf-8"))
        for version in (True, 1.0):
            with self.subTest(version_type=type(version).__name__):
                with patch("analyst.task_interface.Path.read_text",
                           return_value=json.dumps({**data, "schema_version": version})):
                    with self.assertRaisesRegex(ContractError, "^invalid_analyst_profile$"):
                        load_profile()

    def test_cadence_is_inactive_metadata_and_activation_rejected(self):
        data = json.loads(Path(__file__).with_name("identity.v1.json").read_text("utf-8"))
        self.assertIs(data["automation_active"], False)
        self.assertEqual((data["engineering_allocation_percent"],
                          data["analyst_allocation_max_percent"],
                          data["allocation_review_after_hours"]), (80, 20, 48))
        self.assertEqual(data["inactive_contact_targets_minutes"], {
            "LINK": 5, "Skynet": 15, "Morpheus": 30, "Oráculo": 30,
            "Merovíngio": 30, "Guardião": 30, "Smith": 60,
            "Engenheiro": 60, "Analista operacional": 60})
        with self.assertRaisesRegex(ContractError, "^analyst_activation_not_supported$"):
            self.prepare(profile=replace(self.profile, automation_active=True))


class AnalystContractIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "analyst-contract.sqlite")
        self.db = SQLiteFixture(self.path)
        self.profile = load_profile()
        self.task = AnalystTask("github:owner/repo:113", "review_evidence", "1.0.0")
        # Synthetic grant made by the existing test fixture, not by the client.
        self.lease = Lease(self.task.task_id, self.profile.agent_id, 1, 1100)
        self.db.grant(self.lease, 1000)

    def send(self, lease, event_id, timestamp, status, now):
        from dataclasses import asdict
        scope = frozenset([self.task.task_id])
        prepared = prepare_event(self.profile, self.task, lease,
                                 verified_agent_id=self.profile.agent_id,
                                 authorized_task_ids=scope, event_id=event_id,
                                 timestamp=timestamp, status=status)
        wire = json.dumps(asdict(prepared)).encode("utf-8")
        received = decode_worker_event(wire)
        return apply_event(self.db, received, verified_agent_id=self.profile.agent_id,
                           authorized_task_ids=scope, clock=lambda: now)

    def test_client_roundtrip_duplicate_after_fixture_reopen(self):
        args = (self.lease, "start-1", 1000, "running", 1000)
        self.assertEqual(self.send(*args), "accepted")
        self.db = SQLiteFixture(self.path)
        self.assertEqual(self.send(*args), "duplicate")
        self.assertEqual(self.db.read(self.task.task_id).status, "running")

    def test_expired_client_fenced_after_fixture_recovery(self):
        self.assertEqual(self.send(self.lease, "start-1", 1000, "running", 1000), "accepted")
        self.db = SQLiteFixture(self.path)
        replacement = replace(self.lease, attempt=2, lease_until=1220)
        self.db.grant(replacement, 1100)
        with self.assertRaisesRegex(ContractError, "^stale_owner$"):
            self.send(self.lease, "old-done", 1100, "succeeded", 1100)
        self.assertEqual(self.send(replacement, "start-2", 1100, "running", 1100), "accepted")
        self.assertEqual(self.send(replacement, "done-2", 1110, "succeeded", 1110), "accepted")
        with self.db.transaction() as tx:
            self.assertIsNone(tx.receipt("old-done"))
            self.assertEqual(tx.lease(self.task.task_id).attempt, 2)
            self.assertEqual(tx.lease(self.task.task_id).status, "succeeded")


if __name__ == "__main__":
    unittest.main()
