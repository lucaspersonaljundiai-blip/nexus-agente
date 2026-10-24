"""Structural review fixtures only; no claim of actual WhatsApp or PG proof."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest

from trinity_confirmation_review_contract import check_confirmation_review_packet

UTC = timezone.utc


def moment(h):
    return datetime(2026, 10, 26, h, tzinfo=UTC).isoformat(timespec="microseconds")


def fixture():
    command = dict(operator_id="operator", patient_ref="patient-token",
        google_account="account", service_id="cleaning", slot_id="slot-1",
        time_zone="America/Sao_Paulo", schedule_version="schedule-v1",
        confirmation_ref="confirm-1", idempotency_key="idempotent-1",
        clinic_id="clinic", calendar_id="calendar", professional_id="dentist",
        unit_id="unit-1", booking_id="booking", operation_id="operation",
        operation="create", start=moment(14), end=moment(15),
        expected_etag=None, schema_version=2)
    canonical = json.dumps(command, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    selection = {name: command[name] for name in (
        "clinic_id", "patient_ref", "service_id", "professional_id", "unit_id",
        "calendar_id", "google_account", "slot_id", "start", "end",
        "time_zone", "schedule_version", "booking_id")}
    policy = dict(clinic_id="clinic", professional_id="dentist", unit_id="unit-1",
                  service_id="cleaning", revision="policy-r2",
                  source_ref="trusted-config-row",
                  buffer_before_seconds=300, buffer_after_seconds=600)
    policy["config_digest"] = hashlib.sha256(json.dumps(policy, sort_keys=True,
        separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    offer = dict(**selection, command_sha256=digest, offer_ref="offered-1",
                 expires_at=moment(13), policy_revision="policy-r2",
                 policy_source_ref=policy["source_ref"],
                 config_digest=policy["config_digest"])
    source = dict(clinic_id="clinic", patient_ref="patient-token",
                  confirmation_ref="confirm-1", command_sha256=digest,
                  offer_ref="offered-1", inbound_event_ref="meta-event",
                  source_message_ref="meta-message", patient_action="explicit_confirm",
                  received_at=moment(12), confirmed_at=moment(12),
                  committed_confirmation_ref="pg-commit-ref")
    return canonical, offer, source, policy


class ConfirmationReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.canonical, self.offer, self.source, self.policy = fixture()

    def check(self):
        return check_confirmation_review_packet(self.canonical, offer=self.offer,
                                                source=self.source, policy=self.policy)

    def test_valid_shape_is_not_authorization(self):
        self.assertIsNone(self.check())
        self.assertNotIn("authorized", self.source)
        self.assertNotIn("write_grant", self.policy)

    def test_mutated_selection_fails_despite_same_digest(self):
        for name in ("patient_ref", "clinic_id", "service_id", "professional_id",
                     "unit_id", "calendar_id", "google_account", "slot_id",
                     "start", "end", "time_zone", "schedule_version", "booking_id"):
            with self.subTest(field=name):
                canonical, offer, source, policy = fixture()
                offer[name] = "wrong"
                with self.assertRaises(ValueError):
                    check_confirmation_review_packet(canonical, offer=offer,
                                                     source=source, policy=policy)

    def test_missing_or_invented_source_and_commit_fail(self):
        for field, bad in (("inbound_event_ref", ""), ("source_message_ref", ""),
                           ("patient_action", "CONFIRMAR"),
                           ("committed_confirmation_ref", ""),
                           ("offer_ref", "unrelated"),
                           ("confirmation_ref", "unrelated"),
                           ("patient_ref", "different-patient"),
                           ("clinic_id", "different-clinic"),
                           ("command_sha256", "0" * 64)):
            with self.subTest(field=field):
                _, _, source, _ = fixture()
                original = self.source
                self.source = source
                try:
                    self.source[field] = bad
                    with self.assertRaises(ValueError): self.check()
                finally:
                    self.source = original

    def test_missing_extra_and_nonstrict_keys_fail(self):
        for obj, key, value in ((self.offer, "offer_ref", None),
                                (self.source, "source_message_ref", None),
                                (self.policy, "revision", None)):
            baseline = copy.deepcopy(obj)
            del obj[key]
            with self.assertRaises(ValueError): self.check()
            obj.clear(); obj.update(baseline)
            obj["caller_authorized"] = True
            with self.assertRaises(ValueError): self.check()
            obj.clear(); obj.update(baseline)
        self.source["inbound_event_ref"] = True
        with self.assertRaises(ValueError): self.check()

    def test_buffer_configuration_must_bind_same_revision(self):
        for key, value in (("revision", "different"), ("config_digest", "0" * 64),
                           ("clinic_id", "other"), ("service_id", "other"),
                           ("buffer_before_seconds", -1),
                           ("buffer_after_seconds", True),
                           ("buffer_after_seconds", 86401)):
            with self.subTest(field=key):
                self.policy = fixture()[3]
                self.policy[key] = value
                with self.assertRaises(ValueError): self.check()

    def test_buffer_tampering_cannot_reuse_old_digest(self):
        # A digest copied from the offer must cover the actual stored buffers.
        self.policy["buffer_before_seconds"] = 0
        with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
            self.check()

    def test_recomputed_untrusted_digest_is_still_not_authority(self):
        # Two caller-controlled documents can agree: this remains only an audit.
        self.policy["buffer_before_seconds"] = 0
        material = {k: v for k, v in self.policy.items() if k != "config_digest"}
        digest = hashlib.sha256(json.dumps(material, sort_keys=True,
            separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        self.policy["config_digest"] = digest
        self.offer["config_digest"] = digest
        self.assertIsNone(self.check())  # never indicates an authenticated source

    def test_offer_digest_and_policy_links_are_immutable(self):
        for field, replacement in (("command_sha256", "0" * 64),
                                   ("policy_revision", "different"),
                                   ("policy_source_ref", "different"),
                                   ("config_digest", "b" * 64),
                                   ("offer_ref", "different")):
            with self.subTest(field=field):
                self.offer = fixture()[1]
                self.offer[field] = replacement
                with self.assertRaises(ValueError): self.check()

    def test_confirmation_must_precede_offer_expiration(self):
        for bad in (moment(13), moment(14), "2026-10-26T12:00:00", "not-time"):
            with self.subTest(value=bad):
                self.source = fixture()[2]
                self.source["confirmed_at"] = bad
                with self.assertRaises(ValueError): self.check()
        self.source = fixture()[2]
        self.source["received_at"] = moment(13)
        with self.assertRaises(ValueError): self.check()

    def test_reject_noncanonical_duplicates_and_nonfinite(self):
        self.canonical = self.canonical.replace('"booking_id":"booking",',
                                                 '"booking_id":"booking","booking_id":"booking",')
        with self.assertRaises(ValueError): self.check()
        self.canonical = fixture()[0].replace('"schema_version":2',
                                               '"schema_version":NaN')
        with self.assertRaises(ValueError): self.check()

    def test_reject_changed_command_even_without_changed_proof(self):
        for field, value in (("patient_ref", "other-patient"),
                             ("operation", "cancel"), ("schema_version", 1),
                             ("expected_etag", "etag"), ("end", moment(14)),
                             ("time_zone", "Made/Up")):
            with self.subTest(field=field):
                command = json.loads(fixture()[0]); command[field] = value
                self.canonical = json.dumps(command, sort_keys=True,
                    separators=(",", ":"), ensure_ascii=True)
                with self.assertRaises(ValueError): self.check()

    def test_expired_offer_and_invalid_policy_inputs(self):
        self.offer["expires_at"] = moment(12)
        with self.assertRaises(ValueError): self.check()
        self.offer = fixture()[1]
        self.policy["config_digest"] = "not-a-digest"
        with self.assertRaises(ValueError): self.check()


    def test_schema_version_exact_integer_with_recomputed_command_digest(self):
        # A canonical 2.0 command with fully consistent hashes used to bypass
        # the former numeric-equality check; the type check must reject it.
        self.assertIsNone(self.check())
        for value in (2.0, 2.5, True, "2", None, [2], {"version": 2}):
            with self.subTest(schema_version=repr(value)):
                canonical, offer, source, policy = fixture()
                command = json.loads(canonical)
                command["schema_version"] = value
                altered = json.dumps(command, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False)
                digest = hashlib.sha256(altered.encode("utf-8")).hexdigest()
                offer["command_sha256"] = digest
                source["command_sha256"] = digest
                with self.assertRaisesRegex(ValueError, "invalid CREATE canonical command"):
                    check_confirmation_review_packet(altered, offer=offer,
                                                     source=source, policy=policy)


    def test_policy_source_ref_bound_but_not_authenticated(self):
        # A policy source pointer must agree with the recorded offer.
        self.offer["policy_source_ref"] = "unrelated-row"
        with self.assertRaisesRegex(ValueError, "policy provenance"):
            self.check()

        # Two falsified documents may still pass structural checks if they
        # agree and rehash. Only a separate trusted registry proves approval.
        self.canonical, self.offer, self.source, self.policy = fixture()
        self.policy["source_ref"] = "invented-approved-row"
        material = {k: v for k, v in self.policy.items() if k != "config_digest"}
        digest = hashlib.sha256(json.dumps(material, sort_keys=True,
            separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        self.policy["config_digest"] = digest
        self.offer["policy_source_ref"] = self.policy["source_ref"]
        self.offer["config_digest"] = digest
        self.assertIsNone(self.check())  # never a provenance/permission proof

if __name__ == "__main__":
    unittest.main()
