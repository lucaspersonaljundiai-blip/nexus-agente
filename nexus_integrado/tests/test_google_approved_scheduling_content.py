"""Typed v2 custody and exact v1 compatibility; no rules adapter/availability."""
from dataclasses import asdict, replace
from datetime import timedelta
from hashlib import sha256
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from tests import test_google_approved_service_config_pg as fixture
from nexus_adaptacao.google_approved_service_config_pg import (
    _content_data, _instant, _canonical, _decode_approved_row, _SCOPE_FIELDS,
    _MAX_APPROVED_CIPHERTEXT_BYTES, ApprovedServiceConfigUnavailable,
)
from nexus_adaptacao.google_approved_scheduling_content import (
    ApprovedCandidateContent, ApprovedSchedulingContent, scheduling_data, scheduling_from_data,
)


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ApprovedConfigTests()
        self.f.setUp()
        self.now = fixture.NOW
        self.rules = ApprovedSchedulingContent(
            specialty='explicit-specialty', required_resources=frozenset({'chair'}),
            minimum_notice_minutes=30, first_visit_allowed=False, requires_human_approval=True,
            practitioner_specialties=frozenset({'explicit-specialty'}),
            practitioner_permitted_service_ids=frozenset({'service'}), practitioner_active=True,
            period_start=self.now, period_end=self.now+timedelta(days=1),
            candidates=(ApprovedCandidateContent('explicit-slot',self.now+timedelta(hours=1),
                self.now+timedelta(hours=2),frozenset({'chair'}),'available'),))
    def content(self, **changes):
        return replace(self.f.content, scheduling_rules=self.rules, **changes)
    def encode(self, rules=None, **changes):
        kwargs = dict(duration_minutes=30,buffer_before_seconds=300,buffer_after_seconds=600) | changes
        return scheduling_data(self.rules if rules is None else rules, **kwargs)
    def row(self):
        head, r = self.f.db.head, self.f.db.revisions[self.f.db.head['revision']]
        return (head['source'],head['revoked'],head['revoke_ref'],r[1],r[3],r[4],r[5],r[6],r[7],*r[8:])
    def decoded(self, row):
        binding = {name:getattr(self.f.admin.read(self.f.fixture.env,service_id='service',
            professional_id='professional',unit_id='unit'),name) for name in _SCOPE_FIELDS}
        return _decode_approved_row(self.f.fixture.store,row,binding,self.now)

    def test_v1_exact_canonical_and_digest_no_optional_null_backfill(self):
        legacy = {name:value for name,value in asdict(self.f.content).items() if name != 'scheduling_rules'}
        legacy['effective_from'] = _instant(self.f.content.effective_from)
        legacy['valid_until'] = _instant(self.f.content.valid_until)
        self.assertEqual(_content_data(self.f.content),legacy)
        original = self.f.approve()
        row = self.row()
        locator = self.f.db.revisions[1][0]
        data = self.f.fixture.store._open('approved-service-config-v1',locator,row[9:])
        self.assertEqual(data['schema_version'],1)
        self.assertNotIn('scheduling_rules',data['content'])
        self.assertEqual(data['content'],legacy)
        self.assertEqual(sha256(_canonical(data).encode()).hexdigest(),original.config_digest)
        self.assertIsNone(self.f.load().content.scheduling_rules)
        self.assertEqual(self.decoded(row),original)

    def test_v2_actual_approval_readback_and_fractional_minute_seconds_preserved(self):
        content = self.content(buffer_before_seconds=61,buffer_after_seconds=121)
        approved = self.f.approve(content)
        self.assertEqual(self.f.load(),approved)
        self.assertEqual(approved.content.scheduling_rules,self.rules)
        self.assertEqual((approved.content.buffer_before_seconds,approved.content.buffer_after_seconds),(61,121))
        row = self.row()
        locator = self.f.db.revisions[1][0]
        data = self.f.fixture.store._open('approved-service-config-v1',locator,row[9:])
        self.assertEqual(data['schema_version'],2)
        self.assertEqual(self.decoded(row),approved)
        # Candidate end is the supplied capacity, not duration-derived event end.
        self.assertEqual(approved.content.scheduling_rules.candidates[0].end,self.now+timedelta(hours=2))

    def test_service_reader_consumes_same_v2_custody_without_admin_identity(self):
        from tests import test_google_service_approved_config_pg as service_fixture
        service = service_fixture.ServiceConfigTests()
        service.setUp()
        second = service.human.approve(replace(service.human.content,scheduling_rules=self.rules),expected=1)
        h, r = service.human.db.head, service.human.db.revisions[second.revision]
        service.db.policy_row = (h['source'],h['revoked'],h['revoke_ref'],r[1],r[3],r[4],r[5],r[6],r[7],*r[8:])
        service.approved = second
        self.assertEqual(service.discover(),second)
        self.assertEqual(service.pinned(),second)

    def test_missing_extra_duplicate_and_noncanonical_fields_fail_closed(self):
        data = self.encode()
        for changed in ({k:v for k,v in data.items() if k != 'first_visit_allowed'},
                        data | {'contact_authorized':True},
                        data | {'required_resources':['chair','chair']},
                        data | {'candidates':[dict(data['candidates'][0],patient_ref='invented')]}):
            with self.assertRaises(ValueError): scheduling_from_data(changed)
        for changes in ({'minimum_notice_minutes':True}, {'first_visit_allowed':None},
                        {'required_resources':['chair']}, {'practitioner_active':1}):
            with self.assertRaises(ValueError): self.encode(replace(self.rules,**changes))
        with self.assertRaises(ValueError): self.encode(replace(self.rules,candidates=self.rules.candidates*2))

    def test_seconds_capacity_and_coverage_checks_no_rounding(self):
        slot = self.rules.candidates[0]
        # 30min +61sec does NOT fit a capacity of31min. No rounding to1min.
        short = replace(slot,end=slot.start+timedelta(minutes=31))
        with self.assertRaises(ValueError):
            self.encode(replace(self.rules,candidates=(short,)),buffer_after_seconds=61)
        early = replace(slot,start=self.now+timedelta(seconds=60))
        with self.assertRaises(ValueError):
            self.encode(replace(self.rules,candidates=(early,)),buffer_before_seconds=61)
        outside = replace(slot,end=self.rules.period_end+timedelta(seconds=1))
        with self.assertRaises(ValueError): self.encode(replace(self.rules,candidates=(outside,)))

    def test_physical_utc_normalization_and_bounded_collections(self):
        zone = ZoneInfo('America/Sao_Paulo')
        slot = self.rules.candidates[0]
        local = replace(self.rules,period_start=self.rules.period_start.astimezone(zone),
            period_end=self.rules.period_end.astimezone(zone),candidates=(replace(slot,
                start=slot.start.astimezone(zone),end=slot.end.astimezone(zone)),))
        self.assertEqual(self.encode(local),self.encode())
        self.assertEqual(self.encode(scheduling_from_data(self.encode())),self.encode())
        for changes in ({'period_end':self.now+timedelta(days=47)},
                        {'period_start':self.now.replace(tzinfo=None)},
                        {'required_resources':frozenset(str(i) for i in range(129))},
                        {'candidates':self.rules.candidates*1001}):
            with self.assertRaises(ValueError): self.encode(replace(self.rules,**changes))

    def test_aggregate_budget_rejects_before_approval_io_and_exact_canonical_boundary(self):
        resources = frozenset(f'r{i:03d}'+'x'*246 for i in range(128))
        slot = self.rules.candidates[0]
        huge = replace(self.rules,candidates=tuple(replace(slot,slot_id=f'slot-{i}',
            resource_ids=resources) for i in range(20)))
        with patch.object(self.f.fixture.store,'_seal') as seal:
            with self.assertRaises(ApprovedServiceConfigUnavailable):
                self.f.approve(replace(self.f.content,scheduling_rules=huge))
            seal.assert_not_called()
        self.assertEqual(self.f.db.calls,[])
        two = replace(self.rules,candidates=(slot,replace(slot,slot_id='second')))
        encoded = self.encode(two)
        size = len(_canonical(encoded).encode('utf-8'))
        with patch('nexus_adaptacao.google_approved_scheduling_content.MAX_SCHEDULING_CANONICAL_BYTES',size):
            self.assertEqual(self.encode(two),encoded)
        with patch('nexus_adaptacao.google_approved_scheduling_content.MAX_SCHEDULING_CANONICAL_BYTES',size-1):
            with self.assertRaises(ValueError): self.encode(two)

    def test_oversize_ciphertext_rejected_before_decrypt_including_multibyte_view(self):
        self.f.approve(self.content())
        original = self.row()
        binding = dict(clinic_id='clinic',calendar_id='calendar@example.invalid',
                       service_id='service',professional_id='professional',unit_id='unit')
        oversized = bytearray((_MAX_APPROVED_CIPHERTEXT_BYTES//8+1)*8)
        for blob in (oversized,memoryview(oversized).cast('Q')):
            row = list(original)
            row[11] = blob
            with patch.object(self.f.fixture.store,'_open') as decrypt:
                with self.assertRaises(ValueError):
                    _decode_approved_row(self.f.fixture.store,tuple(row),binding,self.now)
                decrypt.assert_not_called()

    def test_schema_payload_mismatch_denied_even_with_resealed_valid_digest(self):
        self.f.approve(self.content())
        original = self.row()
        locator = self.f.db.revisions[1][0]
        data = self.f.fixture.store._open('approved-service-config-v1',locator,original[9:])
        for mutate in (lambda d:d.update(schema_version=1),
                       lambda d:d['content'].pop('scheduling_rules'),
                       lambda d:d['content'].update(scheduling_rules=None)):
            from copy import deepcopy
            changed = deepcopy(data)
            mutate(changed)
            row = list(original)
            row[4] = sha256(_canonical(changed).encode()).digest()
            row[9:] = self.f.fixture.store._seal('approved-service-config-v1',locator,changed)
            with self.assertRaises(ValueError): self.decoded(tuple(row))


if __name__ == '__main__': unittest.main()
