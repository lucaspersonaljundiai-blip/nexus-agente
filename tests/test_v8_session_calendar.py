"""Local fixtures only: real V6 coordinator/candidate, no provider or PG access."""
from contextlib import contextmanager
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.v8_session_calendar import (
    CalendarSlot, CalendarUnavailable, OriginalCalendarProvider, SessionCalendarAdapter,
)
from scripts.v6_independent_gate import V6WriteGate
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import TestCalendarGrant, HttpResponse
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import StoredWriteCredentialSnapshot
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_integrado.nexus_adaptacao.rules import Appointment


NOW = datetime(2026, 11, 19, 20, 0, tzinfo=timezone.utc)
BINDING = dict(clinic_id="clinic-ci", calendar_id="calendar-ci", professional_id="professional-ci", unit_id="unit-ci")


def session():
    return dict(session_id="session-ci", **BINDING, sender_digest="d" * 64, binding_hash="e" * 64,
        patient_sender="patient-ci", professional_sender="professional-ci", phone_id="phone-ci", answers={"exams": "yes"},
        audio_enabled=False, confirmed_at=(NOW - timedelta(hours=2)).isoformat(),
        expires_at=(NOW + timedelta(hours=24)).isoformat(), self_review_approved=False,
        phase="APPROVED", generation=1, revision=8,
        state=dict(options=[dict(slot_id="slot-ci", start=(NOW + timedelta(hours=2)).isoformat(),
                                 end=(NOW + timedelta(hours=2, minutes=30)).isoformat())],
            selected_slot="slot-ci", selection_event_digest="a" * 64, confirmation_event_digest="b" * 64,
            professional_event_digest="c" * 64, professional_expires_at=(NOW + timedelta(minutes=3)).isoformat(), booking=None))


class Store:
    def __init__(self, initial, trace):
        self.current, self.trace, self.epochs = copy.deepcopy(initial), trace, {}
        self.fail_phase = None
        self.finish_unknown = False
        self.epoch_unknown = False
        self.claim_unknown = False
        self.signed = {"a" * 64, "b" * 64, "c" * 64}

    def snapshot(self, session_id):
        return copy.deepcopy(self.current) if session_id == self.current["session_id"] else None

    def claim_epoch(self, session_id, *, epoch_id, purpose, config):
        if epoch_id in self.epochs:
            return {"status": "ALREADY_CLAIMED", "epoch": self.epochs[epoch_id]}
        self.epochs[epoch_id] = dict(epoch_id=epoch_id, purpose=purpose, config=copy.deepcopy(config), phase="CLAIMED")
        self.trace.append("epoch_claim")
        return {"status": "COMMIT_UNKNOWN_NO_RETRY" if self.epoch_unknown else "CLAIMED", "epoch": self.epochs[epoch_id]}

    def record_epoch(self, session_id, epoch_id, *, phase, policy_revision=None, outcome=None):
        self.trace.append(phase)
        self.epochs[epoch_id].update(phase=phase, policy_revision=policy_revision, outcome=outcome)
        return {"status": "COMMIT_UNKNOWN_NO_RETRY" if phase == self.fail_phase else "RECORDED"}

    def claim_booking_once(self, session_id, *, expected_revision, booking_run_id, operation_ref, event_ref):
        if self.current["phase"] != "APPROVED" or self.current["revision"] != expected_revision:
            return {"status": "ALREADY_CLAIMED"}
        self.trace.append("global_claim")
        self.current.update(phase="BOOKING", revision=expected_revision + 1)
        self.current["state"]["booking"] = dict(status="CLAIMED", run_id=booking_run_id,
            operation_ref=operation_ref, event_id=None, verified_at=None)
        return {"status": "COMMIT_UNKNOWN_NO_RETRY" if self.claim_unknown else "CLAIMED", "session": self.snapshot(session_id)}

    def finish_booking_once(self, session_id, *, outcome, provider_id=None, event_ref):
        self.trace.append("finish:" + outcome)
        if self.finish_unknown:
            return {"status": "COMMIT_UNKNOWN_NO_RETRY"}
        self.current["phase"] = "CONFIRMED" if outcome == "CONFIRMED" else "HOLD"
        self.current["state"]["booking"].update(status=outcome, event_id=provider_id)
        self.current["revision"] += 1
        return {"status": "RECORDED", "session": self.snapshot(session_id)}

    def authorize(self, snapshot, request):
        state = snapshot["state"]
        proofs = {state[k] for k in ("selection_event_digest", "confirmation_event_digest", "professional_event_digest")}
        return (snapshot == self.current and proofs <= self.signed and snapshot["phase"] == "BOOKING"
                and state["booking"]["status"] == "CLAIMED"
                and (state["booking"]["run_id"], state["booking"]["operation_ref"]) == (request.run_id, request.operation_ref))


class Ledger:
    def __init__(self, trace):
        self.trace, self.state, self.leases, self.counter = trace, None, set(), 0
        self.allowed, self.lease_valid, self.confirmed = True, True, True

    def authorize_under_lock(self, req):
        return self.allowed

    @contextmanager
    def provider_lease(self, req):
        self.counter += 1
        lease = "v6-io-" + format(self.counter, "048x")
        self.leases.add(lease)
        self.trace.append("lease")
        try:
            yield lease
        finally:
            self.leases.remove(lease)
            self.trace.append("release")

    def provider_lease_active_under_lock(self, req, lease):
        return self.lease_valid and lease in self.leases

    def claim_once(self, req):
        self.trace.append("v6_claim")
        self.state = "CLAIMED"
        return self.state

    def mark_write_attempt_once(self, req):
        self.trace.append("write_attempt")
        self.state = "WRITE_ATTEMPTED"
        return True

    def confirm_once(self, req, event_id):
        self.trace.append("v6_confirm")
        if self.confirmed:
            self.state = "CONFIRMED"
        return self.confirmed


class Google:
    def __init__(self, provider):
        self.provider, self.event, self.posts, self.gets = provider, None, 0, 0
        self.late_busy = False
        self.post_unknown = False
        self.on_get = None
        self.foreign_busy = False

    def __call__(self, request):
        self.provider.trace.append(request.method)
        if request.method == "GET":
            self.gets += 1
            if self.on_get:
                self.on_get(self.gets)
            return HttpResponse(200, self.event) if self.event else HttpResponse(404)
        if request.method == "POST":
            self.posts += 1
            if self.post_unknown:
                return HttpResponse(0)
            self.event = copy.deepcopy(request.body) | {"etag": '"fixture"'}
            return HttpResponse(201, self.event)
        raise AssertionError("Unexpected provider mutation")

    def busy(self, calendar, professional, unit, start, end):
        self.provider.trace.append("fresh_busy")
        blockers = (Appointment("busy-ci", "", professional, unit, start, end),) if self.late_busy else ()
        return GoogleBusySnapshot("foreign-ci" if self.foreign_busy else calendar, professional, unit,
            start, end, self.provider.now, blockers, "f" * 64)


class Provider:
    def __init__(self, trace):
        self.trace, self.now, self.binding, self.service_id = trace, NOW, BINDING, "solo-test"
        self.ledger, self.google = Ledger(trace), Google(self)
        self.running, self.busy = False, False
        self.start_status = "STARTED"
        self.provision_status = "V7_PILOT_READY_COMMIT_ACK_NO_START"
        self.stop_status = None
        self.authority_current = True
        self.refresh_status = "V6_REFRESH_STORED_VERIFIED_NO_CREATE"
        self.refresh_evidence = dict(status="ELIGIBLE", credential_version="1" * 64,
            credential_expires_at=(NOW - timedelta(minutes=3)).isoformat(), consent_until=(NOW + timedelta(hours=4)).isoformat())

    def matches(self, snapshot):
        return all(snapshot[k] == v for k, v in BINDING.items())

    def availability(self, candidates):
        self.trace.append("availability")
        return dict(status="AVAILABLE", slots=[] if self.busy else [s.as_dict() for s in candidates],
            consent_until=(NOW + timedelta(hours=4)).isoformat(), credential_expires_at=(NOW + timedelta(hours=1)).isoformat())

    def epoch_config(self, snapshot, slot, *, run_id, offer_ref):
        return dict(run_id=run_id, offer_ref=offer_ref, recipient=snapshot["patient_sender"], service_id=self.service_id,
            slot_id=slot.slot_id, start=slot.start.isoformat(), end=slot.end.isoformat(), opens_at=self.now.isoformat(),
            closes_at=(self.now + timedelta(minutes=10)).isoformat(), authority_until=(self.now + timedelta(minutes=10, seconds=30)).isoformat(),
            calendar_summary="NEXUS — Testes")

    def provision(self, config):
        self.trace.append("provision")
        return self.provision_status, {"policy_revision": 7}

    def runtime(self, config, revision):
        self.trace.append("runtime")
        self.config = config
        authority = SimpleNamespace(current=lambda: self.authority_current, grant=lambda: TestCalendarGrant(
            **BINDING, expires_at=NOW + timedelta(hours=1), token="fixture-token-" + "x" * 32, scopes=WRITE_SCOPES, enabled=True))

        def start():
            self.trace.append("start")
            self.running = self.start_status == "STARTED"
            return self.start_status

        def gate(valid):
            return V6WriteGate(self.now, datetime.fromisoformat(config["opens_at"]),
                datetime.fromisoformat(config["closes_at"]), datetime.fromisoformat(config["authority_until"]),
                config["run_id"], BINDING["calendar_id"], "nexus_v6_test", self.running, valid, True, True)
        return SimpleNamespace(authority=authority, ledger=self.ledger, google=self.google, start_once=start, gate=gate)

    def stop(self, config, revision):
        self.trace.append("stop")
        self.running = False
        if self.stop_status:
            return self.stop_status
        return ("V7_RUN_CLOSED_CREATE_DISABLED" if self.ledger.state in (None, "CONFIRMED") and not self.ledger.leases
                else "V7_RUN_HELD_RECONCILIATION_REQUIRED")

    def refresh_eligibility(self):
        return self.refresh_evidence

    def refresh_once(self, evidence):
        self.trace.append("oauth_refresh")
        return self.refresh_status


class BookingTests(unittest.TestCase):
    def setUp(self):
        self.trace = []
        self.snapshot = session()
        self.store = Store(self.snapshot, self.trace)
        self.provider = Provider(self.trace)
        self.adapter = SessionCalendarAdapter(provider=self.provider, store=self.store,
            session_authority=self.store.authorize, clock=lambda: self.provider.now, enabled=True)

    def book(self):
        return self.adapter.book(self.snapshot)

    def test_waitlist_dispatch_read_does_not_authorize_create(self):
        # A dispatcher may inspect availability, but ordinary CREATE must
        # independently obtain admission before claiming or provisioning.
        calls = []
        def permits(slot, *, session=None, _dispatch_read=False):
            calls.append((slot['slot_id'], session is not None, _dispatch_read))
            return _dispatch_read
        self.adapter.slot_waitlist = SimpleNamespace(permits=permits)
        options = self.snapshot['state']['options']
        self.assertEqual(self.adapter.availability(options)['slots'], [])
        self.assertEqual(self.adapter.availability_for_waitlist(options)['slots'], options)
        self.assertEqual(self.book(), {'status': 'CONFLICT'})
        self.assertEqual(self.provider.google.posts, 0)
        self.assertIsNone(self.provider.ledger.state)
        self.assertEqual(self.store.epochs, {})
        self.assertNotIn('global_claim', self.trace)
        self.assertNotIn('provision', self.trace)
        self.assertEqual(calls, [('slot-ci', False, False),
                                 ('slot-ci', False, True),
                                 ('slot-ci', True, False)])

    def test_waitlist_recheck_blocks_create_after_initial_admission(self):
        # The second check is through ordinary availability, not dispatcher
        # inspection. A hold appearing between the two checks wins.
        calls = []
        def permits(slot, *, session=None, _dispatch_read=False):
            calls.append(_dispatch_read)
            return len(calls) == 1
        self.adapter.slot_waitlist = SimpleNamespace(permits=permits)
        self.assertEqual(self.book(), {'status': 'CONFLICT'})
        self.assertEqual(calls, [False, False])
        self.assertEqual(self.provider.google.posts, 0)
        self.assertEqual(self.store.epochs, {})
        self.assertNotIn('global_claim', self.trace)
        self.assertNotIn('provision', self.trace)

    def test_native_patch_availability_uses_ordinary_interval_guard(self):
        from tests.test_v8_booking_calendar import NativeBookingCalendarTests
        native = NativeBookingCalendarTests()
        native.setUp()
        calls = []
        def permits(slot, *, session=None, _dispatch_read=False):
            calls.append((slot['slot_id'], slot['start'], slot['end'], _dispatch_read))
            return _dispatch_read
        self.adapter.slot_waitlist = SimpleNamespace(permits=permits)
        def available(origin, current, target):
            candidate = dict(slot_id='v8native-target',
                             start=target[0].isoformat(), end=target[1].isoformat())
            result = self.adapter.availability([candidate])
            return result['status'] == 'AVAILABLE' and len(result['slots']) == 1
        result = native.execute(availability=available)
        self.assertEqual(result.state, 'CONFLICT')
        self.assertEqual(native.calls, [])
        self.assertEqual(calls, [('v8native-target',
            native.intent.target_starts_at.isoformat(),
            native.intent.target_ends_at.isoformat(), False)])

    def test_real_candidate_and_coordinator_create_once_with_prior_journals_and_final_stop(self):
        result = self.book()
        self.assertEqual(result["status"], "CONFIRMED")
        self.assertEqual(self.provider.google.posts, 1)
        self.assertEqual(self.provider.ledger.state, "CONFIRMED")
        self.assertFalse(self.provider.ledger.leases)
        for before, after in (("availability", "global_claim"), ("epoch_claim", "provision"),
                ("PROVISION_ATTEMPTED", "provision"), ("global_claim", "start"), ("PREPARED", "start"),
                ("START_ATTEMPTED", "start"), ("EXECUTE_ATTEMPTED", "v6_claim"),
                ("write_attempt", "POST"), ("POST", "v6_confirm"), ("v6_confirm", "finish:CONFIRMED"),
                ("STOP_ATTEMPTED", "stop"), ("stop", "CLOSED")):
            self.assertLess(self.trace.index(before), self.trace.index(after), (before, after))
        saved = next(iter(self.store.epochs.values()))
        self.assertTrue(saved["config"]["run_id"].startswith("nia-v6-v7-epoch-"))
        self.assertEqual(saved["config"]["selected_slot"], self.snapshot["state"]["options"][0])
        self.assertEqual(saved["config"]["google_event_id"], result["event_id"])
        self.assertEqual(saved["policy_revision"], 7)
        self.assertEqual(self.provider.google.event["id"], result["event_id"])

    def test_missing_unsigned_or_non_distinct_professional_proof_never_provisions(self):
        for change in (None, "b" * 64, "9" * 64):
            with self.subTest(proof=change):
                self.setUp()
                self.snapshot["state"]["professional_event_digest"] = change
                self.store.current = copy.deepcopy(self.snapshot)
                self.assertNotEqual(self.book()["status"], "CONFIRMED")
                self.assertNotIn("provision", self.trace)
                self.assertNotIn("start", self.trace)
                self.assertEqual(self.provider.google.posts, 0)

    def test_missing_or_unsigned_patient_confirmation_never_provisions(self):
        for change in (None, "a" * 64, "8" * 64):
            self.setUp()
            self.snapshot["state"]["confirmation_event_digest"] = change
            self.store.current = copy.deepcopy(self.snapshot)
            self.book()
            self.assertNotIn("provision", self.trace)

    def test_expired_approval_foreign_binding_and_unapproved_self_review_deny(self):
        for mutation in (lambda s: s["state"].update(professional_expires_at=NOW.isoformat()),
                         lambda s: s.update(calendar_id="foreign-ci"),
                         lambda s: s.update(professional_sender=s["patient_sender"]),
                         lambda s: s.update(expires_at=NOW.isoformat())):
            self.setUp()
            mutation(self.snapshot)
            self.store.current = copy.deepcopy(self.snapshot)
            self.book()
            self.assertNotIn("provision", self.trace)

    def test_stale_selection_conflict_before_any_claim_or_provision(self):
        self.provider.busy = True
        self.assertEqual(self.book()["status"], "CONFLICT")
        self.assertEqual(self.trace, ["availability"])
        self.assertFalse(self.store.epochs)
        self.assertIsNone(self.provider.ledger.state)

    def test_late_conflict_retains_claim_holds_and_never_posts(self):
        self.provider.google.late_busy = True
        result = self.book()
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["stop_status"], "V7_RUN_HELD_RECONCILIATION_REQUIRED")
        self.assertEqual(self.provider.ledger.state, "CLAIMED")
        self.assertEqual(self.provider.google.posts, 0)
        self.assertNotIn("write_attempt", self.trace)
        self.assertFalse(self.provider.ledger.leases)

    def test_foreign_fresh_read_fails_closed_after_claim(self):
        self.provider.google.foreign_busy = True
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertEqual(self.provider.google.posts, 0)

    def test_approval_revoked_after_final_get_blocks_post(self):
        def revoke(count):
            if count == 2:
                self.store.signed.remove("c" * 64)
        self.provider.google.on_get = revoke
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertEqual(self.provider.ledger.state, "WRITE_ATTEMPTED")
        self.assertEqual(self.provider.google.posts, 0)

    def test_wrong_or_missing_global_claim_never_provisions(self):
        original = self.store.claim_booking_once
        def wrong(*a, **kw):
            answer = original(*a, **kw)
            self.store.current["state"]["booking"]["run_id"] = "nia-v6-v7-foreign-ci"
            answer["session"] = self.store.snapshot("session-ci")
            return answer
        self.store.claim_booking_once = wrong
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertNotIn("provision", self.trace)

    def test_uncertain_epoch_global_claim_or_provision_never_retries(self):
        for kind in ("epoch", "global", "provision"):
            self.setUp()
            if kind == "epoch": self.store.epoch_unknown = True
            if kind == "global": self.store.claim_unknown = True
            if kind == "provision": self.provider.provision_status = "V7_PILOT_PROVISION_UNKNOWN_NO_RETRY"
            self.assertEqual(self.book()["status"], "HOLD")
            self.book()
            self.assertLessEqual(self.trace.count("provision"), 1 if kind == "provision" else 0)
            self.assertNotIn("start", self.trace)
            self.assertEqual(self.provider.google.posts, 0)

    def test_lost_prepare_journal_still_uses_known_receipt_to_stop(self):
        self.store.fail_phase = "PREPARED"
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertIn("stop", self.trace)
        self.assertNotIn("start", self.trace)

    def test_replayed_start_never_executes_and_still_stops(self):
        self.provider.start_status = "ALREADY_RUNNING"
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertNotIn("v6_claim", self.trace)
        self.assertIn("stop", self.trace)

    def test_missing_real_lease_never_claims_or_posts(self):
        self.provider.ledger.lease_valid = False
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertNotIn("v6_claim", self.trace)
        self.assertEqual(self.provider.google.posts, 0)

    def test_uncertain_post_is_once_and_preserves_reconciliation(self):
        self.provider.google.post_unknown = True
        self.assertEqual(self.book()["status"], "HOLD")
        self.book()
        self.assertEqual(self.provider.google.posts, 1)
        self.assertEqual(self.provider.ledger.state, "WRITE_ATTEMPTED")

    def test_uncertain_final_commit_does_not_retry_or_downgrade_it(self):
        self.store.finish_unknown = True
        self.assertEqual(self.book()["status"], "HOLD")
        self.assertEqual(self.trace.count("finish:CONFIRMED"), 1)
        self.assertNotIn("finish:PENDING_RECONCILIATION", self.trace)
        self.assertEqual(self.provider.google.posts, 1)

    def test_stop_or_final_journal_uncertainty_is_not_reported_complete(self):
        for failure in ("stop", "CLOSED"):
            self.setUp()
            if failure == "stop": self.provider.stop_status = "V7_STOP_UNKNOWN_PRIVATE_REVIEW"
            else: self.store.fail_phase = "CLOSED"
            self.assertEqual(self.book()["status"], "HOLD")
            self.assertEqual(self.provider.google.posts, 1)

    def test_disabled_has_zero_effects(self):
        self.adapter.enabled = False
        self.assertEqual(self.book()["status"], "DISABLED")
        self.assertEqual(self.adapter.availability(self.snapshot["state"]["options"])["status"], "DISABLED")
        self.assertFalse(self.trace)

    def test_refresh_wait_does_not_claim_and_unknown_refresh_never_repeats(self):
        self.provider.refresh_evidence = {"status": "WAIT_FOR_TOKEN_EXPIRY"}
        self.assertEqual(self.adapter.refresh_if_eligible("session-ci")["status"], "WAIT_FOR_TOKEN_EXPIRY")
        self.assertFalse(self.trace)
        self.setUp()
        self.provider.refresh_status = "V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK"
        self.assertEqual(self.adapter.refresh_if_eligible("session-ci")["status"], "HOLD")
        self.assertEqual(self.adapter.refresh_if_eligible("session-ci")["status"], "HOLD")
        self.assertEqual(self.trace.count("oauth_refresh"), 1)
        self.assertLess(self.trace.index("REFRESH_ATTEMPTED"), self.trace.index("oauth_refresh"))

    def test_refresh_does_not_extend_original_consent(self):
        result = self.adapter.refresh_if_eligible("session-ci")
        self.assertEqual(result["status"], "REFRESHED")
        self.assertEqual(result["consent_until"], self.provider.refresh_evidence["consent_until"])


class OriginalReadTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.p = OriginalCalendarProvider.__new__(OriginalCalendarProvider)
        self.p.clock, self.p.service_id = lambda: self.now, "solo-test"
        self.p.binding = dict(**BINDING, operator_id="operator-ci", google_account="account-ci")
        self.policy = CurrentWritePolicy(**self.p.binding, policy_ref="policy-ci", consent_ref="consent-ci", credential_ref="f" * 64,
            revision=7, valid_until=NOW + timedelta(hours=4), write_enrollment_authorized=True,
            clinic_write_consented=True, create_authorized=False, paused=False, revoked=False)
        b = self.p.binding
        self.credential = StoredWriteCredentialSnapshot(b["operator_id"], b["clinic_id"], b["calendar_id"], b["google_account"],
            "f" * 64, "fixture-token-" + "x" * 32, NOW + timedelta(hours=1), WRITE_SCOPES)
        self.p._policy_expiry = lambda: self.policy.valid_until
        self.p.policies = SimpleNamespace(_load_binding=lambda *a, **kw: self.policy)
        self.p.vault = SimpleNamespace(_load_access_binding=lambda *a, **kw: self.credential)
        self.slots = [CalendarSlot.parse(session()["state"]["options"][0])]

    def test_read_access_with_create_false_requires_exact_scope_and_current_consent(self):
        policy, credential = self.p._read_access()
        self.assertFalse(policy.create_authorized)
        self.assertEqual(credential.granted_scopes, WRITE_SCOPES)
        for changed in ({"revoked": True}, {"paused": True}, {"refresh_authorized": True},
                        {"cancel_authorized": True}, {"reschedule_authorized": True}, {"clinic_write_consented": False}):
            prior = self.policy
            self.policy = replace(prior, **changed)
            with self.assertRaises(CalendarUnavailable): self.p._read_access()
            self.policy = prior
        self.credential = replace(self.credential, granted_scopes=WRITE_SCOPES + ("extra-scope",))
        with self.assertRaises(CalendarUnavailable): self.p._read_access()

    def test_fresh_get_uses_exact_metadata_and_existing_candidates_without_provision(self):
        slot = self.slots[0]
        evidence = GoogleBusySnapshot(BINDING["calendar_id"], BINDING["professional_id"], BINDING["unit_id"],
            slot.start, slot.end, NOW, (), "f" * 64)
        with patch("scripts.v7_private_provision.verify_calendar_metadata", return_value=True) as metadata, \
                patch("nexus_integrado.nexus_adaptacao.google_readonly.fetch_google_busy_snapshot", return_value=evidence) as read, \
                patch("scripts.v7_private_provision.provision_once") as provision:
            answer = self.p.availability(self.slots)
        self.assertEqual(answer["slots"], [slot.as_dict()])
        self.assertEqual(answer["checked_at"], NOW.isoformat())
        self.assertEqual(metadata.call_args.args[1].calendar_summary, "NEXUS — Testes")
        self.assertEqual(read.call_args.kwargs["bearer_token"], self.credential.access_token)
        provision.assert_not_called()

    def test_missing_metadata_changed_policy_or_stale_read_denies(self):
        slot = self.slots[0]
        evidence = GoogleBusySnapshot(BINDING["calendar_id"], BINDING["professional_id"], BINDING["unit_id"],
            slot.start, slot.end, NOW - timedelta(minutes=1), (), "f" * 64)
        with patch("scripts.v7_private_provision.verify_calendar_metadata", return_value=False):
            with self.assertRaises(CalendarUnavailable): self.p.availability(self.slots)
        with patch("scripts.v7_private_provision.verify_calendar_metadata", return_value=True), \
                patch("nexus_integrado.nexus_adaptacao.google_readonly.fetch_google_busy_snapshot", return_value=evidence):
            with self.assertRaises(ValueError): self.p.availability(self.slots)

    def test_epoch_reuses_original_finite_configuration_without_dummy_slot(self):
        from tests.test_v6_private_pilot_runtime import config_data
        s = session()
        s["patient_sender"] = config_data(NOW)["recipient"]
        config = self.p.epoch_config(s, self.slots[0], run_id="nia-v6-v7-epoch-unit-ci", offer_ref="v8epoch-unit-ci")
        self.assertNotIn("additional_slots", config)
        closes = datetime.fromisoformat(config["closes_at"])
        self.assertEqual(closes - NOW, timedelta(minutes=10))
        self.assertLess(datetime.fromisoformat(config["authority_until"]), self.policy.valid_until)
        self.policy = replace(self.policy, valid_until=NOW + timedelta(minutes=5))
        with self.assertRaisesRegex(CalendarUnavailable, "ACCESS_RENEWAL_REQUIRED"):
            self.p.epoch_config(s, self.slots[0], run_id="nia-v6-v7-epoch-unit-ci", offer_ref="v8epoch-unit-ci")

    def test_expired_consent_distinct_from_token_and_no_implicit_refresh(self):
        self.p._policy_expiry = lambda: (_ for _ in ()).throw(CalendarUnavailable("ACCESS_RENEWAL_REQUIRED"))
        with self.assertRaisesRegex(CalendarUnavailable, "ACCESS_RENEWAL_REQUIRED"):
            self.p._read_access()
        self.p._policy_expiry = lambda: self.policy.valid_until
        self.credential = replace(self.credential, expires_at=NOW + timedelta(minutes=1))
        with self.assertRaisesRegex(CalendarUnavailable, "TOKEN_UNAVAILABLE"):
            self.p._read_access()

    def test_invalid_and_duplicate_candidates_are_not_available(self):
        with self.assertRaises(ValueError): CalendarSlot("bad-id", NOW, NOW + timedelta(minutes=15))
        with self.assertRaises(ValueError): self.p.availability(self.slots + self.slots)

    def test_refresh_preflight_keeps_original_closed_run_and_expired_two_minutes_gates(self):
        from tests.test_v6_private_write_refresh_once import RefreshTests
        fixture = RefreshTests()
        fixture.setUp()
        self.p.clock = lambda: fixture.db.now
        self.p._policy_expiry = lambda: fixture.db.now + timedelta(hours=6)
        self.p._refresh_job = fixture.job
        self.assertEqual(self.p.refresh_eligibility()["status"], "ELIGIBLE")
        self.assertIsNone(fixture.db.lock)
        self.assertFalse(fixture.db.refresh)
        fixture.db.active = True
        with self.assertRaises(ValueError): self.p.refresh_eligibility()
        fixture.db.active = False
        import json
        recent = fixture.db.old | {"expires_at": (fixture.db.now - timedelta(minutes=1)).isoformat()}
        fixture.db.row = (*fixture.db.row[:4], json.dumps(recent).encode())
        answer = self.p.refresh_eligibility()
        self.assertEqual(answer["status"], "WAIT_FOR_TOKEN_EXPIRY")
        self.assertEqual(answer["not_before"], (fixture.db.now + timedelta(minutes=1)).isoformat())

    def test_refresh_calls_original_execute_with_original_lock_and_scope_rules(self):
        from tests.test_v6_private_write_refresh_once import RefreshTests
        from scripts.v6_private_write_refresh_once import V6PrivateWriteRefreshOnce
        fixture = RefreshTests()
        fixture.setUp()
        self.p.clock = lambda: fixture.db.now
        self.p._policy_expiry = lambda: fixture.db.now + timedelta(hours=6)
        self.p._refresh_job = fixture.job
        self.p.env = {"NEXUS_V6_PRIVATE_REFRESH_APPROVED": "YES"}
        evidence = self.p.refresh_eligibility()
        original = V6PrivateWriteRefreshOnce.execute
        calls = []
        def transport(*args):
            self.assertIsNotNone(fixture.db.lock)
            self.assertTrue(fixture.db.refresh)
            calls.append(1)
            return fixture.transport_response()
        def execute_original(job, *, approved):
            return original(job, approved=approved, transport=transport)
        with patch.object(V6PrivateWriteRefreshOnce, "execute", execute_original):
            self.assertEqual(self.p.refresh_once(evidence), "V6_REFRESH_STORED_VERIFIED_NO_CREATE")
        self.assertEqual(calls, [1])
        self.assertIsNone(fixture.db.lock)
        self.assertFalse(fixture.db.refresh)
        self.assertEqual(self.p.refresh_eligibility()["status"], "WAIT_FOR_TOKEN_EXPIRY")

    def test_refresh_does_not_run_when_consent_has_less_than_original_margin(self):
        self.p._policy_expiry = lambda: NOW + timedelta(minutes=2)
        with self.assertRaisesRegex(CalendarUnavailable, "ACCESS_RENEWAL_REQUIRED"):
            self.p.refresh_eligibility()


    def test_readback_404_probe_denial_never_retries_event_or_posts(self):
        from urllib.error import HTTPError
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
        slot=self.slots[0]
        intent=WriteIntent(**BINDING,booking_id='run-ci:book-ci',operation_id='op-ci',operation='create',start=slot.start,end=slot.end)
        for code in (401,403,404):
            with self.subTest(code=code), patch("scripts.v8_native_calendar_transport.V8GoogleReadHTTPSClient") as client, patch("scripts.v7_private_provision.verify_calendar_metadata",side_effect=HTTPError('https://www.googleapis.com',code,'denied',{},None)):
                client.return_value.return_value=HttpResponse(404)
                outcome,status,probe=self.p.readback_create(intent)
                self.assertEqual((outcome.state,status,probe),('unknown',404,'SYNC_AUTH_ERROR'))
                self.assertEqual(client.return_value.call_count,1)
                self.assertEqual(client.return_value.call_args.args[0].method,'GET')

    def test_readback_404_verified_access_rechecks_same_event_read_only(self):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
        slot=self.slots[0]
        intent=WriteIntent(**BINDING,booking_id='run-ci:book-ci',operation_id='op-ci',operation='create',start=slot.start,end=slot.end)
        with patch("scripts.v8_native_calendar_transport.V8GoogleReadHTTPSClient") as client, patch("scripts.v7_private_provision.verify_calendar_metadata",return_value=True) as metadata:
            client.return_value.return_value=HttpResponse(404)
            outcome,status,probe=self.p.readback_create(intent)
            self.assertEqual((outcome.state,status,probe),('unknown',404,'ACCESS_VERIFIED'))
            self.assertEqual(client.return_value.call_count,2)
            self.assertTrue(all(call.args[0].method=='GET' for call in client.return_value.call_args_list))
            self.assertEqual(client.return_value.call_args_list[0].args[0].url,client.return_value.call_args_list[1].args[0].url)
            self.assertIs(metadata.call_args.args[2],self.credential)


if __name__ == "__main__":
    unittest.main()
