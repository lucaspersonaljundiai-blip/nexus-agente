import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from nexus_adaptacao.google_approved_scheduling_content import (
    ApprovedSchedulingContent, ApprovedCandidateContent)
from nexus_adaptacao.morpheus_scheduling_rules_bridge import (
    SchedulingSourcePin, adapt_scheduling_content)
from nexus_adaptacao.rules import OfferRequest, available_options


class SchedulingBridgeTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2031, 5, 2, 10, tzinfo=timezone.utc)
        self.row = ApprovedCandidateContent("candidate", self.start,
            self.start + timedelta(minutes=32), frozenset({"chair"}), "available")
        self.content = ApprovedSchedulingContent("dental", frozenset({"chair"}), 10,
            False, False, frozenset({"dental"}), frozenset({"service"}), True,
            self.start-timedelta(minutes=1), self.start+timedelta(hours=1), (self.row,))
        self.pin = SchedulingSourcePin("clinic", "test-calendar", "service", "professional",
            "unit", "config-ref", 7, "a"*64)

    def adapt(self, content=None, **kw):
        args = dict(pin=self.pin, duration_minutes=30, buffer_before_seconds=60,
                    buffer_after_seconds=120)
        args.update(kw)
        return adapt_scheduling_content(self.content if content is None else content, **args)

    def test_complete_mapping_and_pins(self):
        result = self.adapt()
        self.assertEqual(result.pin, self.pin)
        self.assertEqual(result.practitioner.professional_id, "professional")
        self.assertEqual(result.practitioner.permitted_service_ids, frozenset({"service"}))
        slot, = result.candidates
        self.assertEqual((slot.service_id, slot.unit_id, slot.end, slot.resource_ids,
                          slot.status, slot.source_version),
                         ("service", "unit", self.row.end, self.row.resource_ids, "available", "a"*64))
        self.assertEqual((result.service.buffer_before_minutes, result.service.buffer_after_minutes), (1,2))

    def test_uses_existing_engine_with_explicit_synthetic_request(self):
        result = self.adapt()
        self.assertEqual(available_options(OfferRequest("service", "synthetic", True),
            result.service, {"professional": result.practitioner}, result.candidates, (),
            now=self.start-timedelta(minutes=10)), list(result.candidates))

    def test_inactive_and_blocked_status_are_not_promoted(self):
        result = self.adapt(replace(self.content, practitioner_active=False,
            candidates=(replace(self.row, status="blocked"),)))
        self.assertFalse(result.practitioner.active)
        self.assertEqual(result.candidates[0].status, "blocked")

    def test_fractional_minute_rejects_entire_conversion(self):
        for key in ("buffer_before_seconds", "buffer_after_seconds"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.adapt(**{key: 59})

    def test_capacity_and_coverage_fail_closed(self):
        cases = [replace(self.content, period_start=self.start),
                 replace(self.content, candidates=(replace(self.row, end=self.start+timedelta(minutes=30)),)),
                 replace(self.content, period_end=self.start+timedelta(minutes=31))]
        for content in cases:
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.adapt(content)

    def test_duplicate_or_missing_candidates_rejected(self):
        for candidates in ((self.row,self.row), None, []):
            with self.subTest(candidates=candidates), self.assertRaises(ValueError):
                self.adapt(replace(self.content, candidates=candidates))

    def test_explicit_empty_candidates_preserved(self):
        self.assertEqual(self.adapt(replace(self.content, candidates=())).candidates, ())

    def test_utc_normalization_preserves_capacity(self):
        tz = timezone(timedelta(hours=-3))
        row = replace(self.row, start=self.row.start.astimezone(tz), end=self.row.end.astimezone(tz))
        result = self.adapt(replace(self.content, candidates=(row,)))
        self.assertIs(result.candidates[0].start.tzinfo, timezone.utc)
        self.assertEqual(result.candidates[0].end, self.row.end)

    def test_pin_shape_rejects_default_calendar_and_boolean_revision(self):
        for edits in ({"calendar_id":"primary"}, {"revision":True}, {"config_digest":"invalid"}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                replace(self.pin, **edits)

    def test_legacy_content_does_not_infer_rules(self):
        for content in (None, {}, object()):
            with self.subTest(content=content), self.assertRaises(ValueError):
                adapt_scheduling_content(content, pin=self.pin, duration_minutes=30,
                    buffer_before_seconds=0, buffer_after_seconds=0)


if __name__ == "__main__":
    unittest.main()
