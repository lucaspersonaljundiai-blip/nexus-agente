"""Independent CLI integration: real PR62 dependency, synthetic metadata only."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHA = 'a' * 40
RUN = 'synthetic_run_0001'
PREFIX = 'https://github.com/lucaspersonaljundiai-blip/nexus-agente/'


def package(count=10):
    evidence = {'schema_version': 1, 'base_commit': SHA, 'records': [
        {'gate': i % 10 + 1, 'environment': 'provider_sandbox',
         'result': 'passed', 'commit': SHA,
         'evidence_url': PREFIX + 'issues/' + str(i + 1)}
        for i in range(count)]}
    index = {'schema_version': 1, 'run_id': RUN, 'deployed_sha': SHA,
             'bindings': [{'record_index': i, 'run_id': RUN,
                           'deployed_sha': SHA, 'scenario_id': 'scenario_' + str(i)}
                          for i in range(count)]}
    return evidence, index


class WitnessRealCliIntegrationTests(unittest.TestCase):
    def invoke(self, evidence, index, *, strict=False):
        with tempfile.TemporaryDirectory(prefix='synthetic-witness-') as d:
            root = Path(d)
            for name, data in [('evidence.json', evidence), ('index.json', index)]:
                (root / name).write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
            # A fresh interpreter imports the actual sibling module. No patch,
            # stub, installed dependency or inherited PYTHONPATH is involved.
            return subprocess.run([sys.executable, '-E', str(ROOT / 'trinity_witness_correlation.py'),
                                   str(root / 'evidence.json'), str(root / 'index.json')]
                                  + (['--require-v2'] if strict else []),
                                  cwd=root, capture_output=True, text=True, timeout=10,
                                  env={'PATH': os.defpath, 'LANG': 'C.UTF-8'})

    def rejected(self, evidence, index):
        result = self.invoke(evidence, index)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, 'INVALID WITNESS PACKAGE\n')

    def accepted_metadata(self, evidence, index):
        result = self.invoke(evidence, index)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertEqual(report['decision'], 'NO_GO_PENDING_INDEPENDENT_E2E_REVIEW')
        self.assertFalse(report['automatic_approval_performed'])
        self.assertFalse(report['provider_correlation_verified'])
        self.assertEqual(report['bound_record_count'], len(evidence['records']))
        return report

    def test_all_ten_provider_claims_never_approve(self):
        self.accepted_metadata(*package())

    def test_empty_package_never_approves(self):
        self.accepted_metadata(*package(0))

    def test_failed_claim_preserves_no_go(self):
        evidence, index = package()
        evidence['records'][0]['result'] = 'failed'
        self.accepted_metadata(evidence, index)

    def test_real_validator_rejects_url_and_sha_inconsistency(self):
        for url in [PREFIX + 'commit/' + 'b' * 40,
                    'https://invalid.example/SYNTHETIC_PRIVATE_MARKER',
                    PREFIX + 'issues/1?token=SYNTHETIC_PRIVATE_MARKER']:
            with self.subTest(url_kind=url.split('/')[-1]):
                evidence, index = package()
                evidence['records'][0]['evidence_url'] = url
                self.rejected(evidence, index)

    def test_real_validator_rejects_duplicate_evidence(self):
        evidence, index = package(2)
        evidence['records'][1] = copy.deepcopy(evidence['records'][0])
        self.rejected(evidence, index)

    def test_real_validator_rejects_unknown_fields_and_bad_types(self):
        for key, value in [('patient_name', 'SYNTHETIC_PRIVATE_MARKER'),
                           ('gate', True), ('environment', 'production')]:
            with self.subTest(key=key):
                evidence, index = package()
                evidence['records'][0][key] = value
                self.rejected(evidence, index)

    def test_duplicate_json_keys_in_both_files_fail_closed(self):
        evidence, index = package()
        raw_evidence = json.dumps(evidence).replace('"result": "passed"',
            '"result": "failed", "res\\u0075lt": "passed"', 1)
        raw_index = json.dumps(index).replace('"run_id":', '"run_id": "synthetic_other_001", "run_id":', 1)
        self.rejected(raw_evidence, index)
        self.rejected(evidence, raw_index)

    def test_mixed_run_or_deploy_rejected_after_real_validation(self):
        for key, value in [('run_id', 'synthetic_other_001'), ('deployed_sha', 'b' * 40)]:
            with self.subTest(key=key):
                evidence, index = package()
                index['bindings'][5][key] = value
                self.rejected(evidence, index)

    def test_missing_and_duplicate_bindings_rejected(self):
        evidence, index = package()
        missing = copy.deepcopy(index)
        missing['bindings'].pop()
        self.rejected(evidence, missing)
        index['bindings'][1]['record_index'] = 0
        self.rejected(evidence, index)

    def test_manifest_parser_failures_are_sanitized(self):
        evidence, index = package()
        for raw in ['SYNTHETIC_PRIVATE_MARKER', '[' * 10000 + '0' + ']' * 10000,
                    '{"schema_version":' + '9' * 10000 + '}', ' ' * 1000001]:
            with self.subTest(length=len(raw)):
                self.rejected(raw, index)
                self.rejected(evidence, raw)

    def test_maximum_valid_package_and_boundary(self):
        self.accepted_metadata(*package(100))
        self.rejected(*package(101))

    def test_reordered_bindings_and_uppercase_sha_remain_no_go(self):
        evidence, index = package()
        index['bindings'].reverse()
        for binding in index['bindings']:
            binding['deployed_sha'] = SHA.upper()
        report = self.accepted_metadata(evidence, index)
        self.assertEqual(report['declared_deployed_sha'], SHA)

    def v2(self, raw, index):
        sidecar = copy.deepcopy(index)
        sidecar.update(schema_version=2, manifest_sha256=hashlib.sha256(raw.encode('utf-8')).hexdigest())
        return sidecar

    def assert_v2_metadata(self, raw, index):
        result = self.invoke(raw, index)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertTrue(report['manifest_digest_binding_verified'])
        self.assertFalse(report['provider_correlation_verified'])
        self.assertFalse(report['automatic_approval_performed'])
        self.assertEqual(report['decision'], 'NO_GO_PENDING_INDEPENDENT_E2E_REVIEW')

    def test_v2_rejects_same_count_substitution_with_real_upstream(self):
        evidence, index = package(2)
        raw = json.dumps(evidence)
        v2 = self.v2(raw, index)
        self.assert_v2_metadata(raw, v2)
        evidence['records'][0]['result'] = 'failed'
        changed = json.dumps(evidence)
        self.rejected(changed, v2)
        # A newly computed digest accepts the changed package, but never GO.
        self.assert_v2_metadata(changed, self.v2(changed, index))

    def test_v2_binds_exact_serialization_not_parsed_equivalence(self):
        evidence, index = package(2)
        raw = json.dumps(evidence)
        v2 = self.v2(raw, index)
        for alternate in [raw + '\n', json.dumps(evidence, indent=2),
                          raw.replace('passed', 'pa\\u0073sed', 1)]:
            with self.subTest(length=len(alternate)):
                self.assertEqual(json.loads(alternate), evidence)
                self.rejected(alternate, v2)
                self.assert_v2_metadata(alternate, self.v2(alternate, index))

    def test_v2_matching_digest_does_not_bypass_real_contract(self):
        evidence, index = package(2)
        evidence['records'][0]['evidence_url'] = 'https://invalid.example/SYNTHETIC_PRIVATE_MARKER'
        raw = json.dumps(evidence)
        self.rejected(raw, self.v2(raw, index))
        evidence, index = package(2)
        raw = json.dumps(evidence).replace('"result": "passed"', '"result": "failed", "result": "passed"', 1)
        self.rejected(raw, self.v2(raw, index))

    def test_v2_downgrade_is_explicitly_unbound_and_no_go(self):
        evidence, index = package(2)
        raw = json.dumps(evidence)
        v2 = self.v2(raw, index)
        v2['schema_version'] = 1
        self.rejected(raw, v2)  # Digest is not legal in V1.
        del v2['manifest_sha256']
        result = self.invoke(raw, v2)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['manifest_digest_binding_verified'])
        self.assertFalse(report['automatic_approval_performed'])
        self.assertEqual(report['decision'], 'NO_GO_PENDING_INDEPENDENT_E2E_REVIEW')

    def test_v2_exact_byte_limit_with_matching_hash(self):
        evidence, index = package(1)
        raw = json.dumps(evidence)
        padded = raw + ' ' * (1000000 - len(raw.encode('utf-8')))
        self.assert_v2_metadata(padded, self.v2(padded, index))
        over = padded + ' '
        self.rejected(over, self.v2(over, index))

    def strict_rejected(self, evidence, index):
        result = self.invoke(evidence, index, strict=True)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, 'INVALID WITNESS PACKAGE\n')

    def test_strict_blocks_legacy_including_empty_and_downgraded(self):
        for count in (0, 2, 10):
            with self.subTest(count=count):
                evidence, index = package(count)
                self.assertEqual(self.invoke(evidence, index).returncode, 0)
                self.strict_rejected(evidence, index)
                raw = json.dumps(evidence)
                downgraded = self.v2(raw, index)
                downgraded['schema_version'] = 1
                self.strict_rejected(raw, downgraded)
                del downgraded['manifest_sha256']
                self.strict_rejected(raw, downgraded)

    def test_strict_valid_v2_never_approves_real_claims(self):
        for count in (0, 10, 100):
            with self.subTest(count=count):
                evidence, index = package(count)
                raw = json.dumps(evidence)
                result = self.invoke(raw, self.v2(raw, index), strict=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                report = json.loads(result.stdout)
                self.assertTrue(report['manifest_digest_binding_verified'])
                self.assertFalse(report['provider_correlation_verified'])
                self.assertFalse(report['automatic_approval_performed'])
                self.assertEqual(report['decision'], 'NO_GO_PENDING_INDEPENDENT_E2E_REVIEW')

    def test_strict_preserves_digest_upstream_and_binding_rejections(self):
        evidence, index = package(2)
        raw = json.dumps(evidence)
        v2 = self.v2(raw, index)
        self.strict_rejected(raw + '\n', v2)
        evidence['records'][0]['result'] = 'failed'
        self.strict_rejected(json.dumps(evidence), v2)
        evidence['records'][0]['evidence_url'] = 'https://invalid.example/SYNTHETIC_PRIVATE_MARKER'
        invalid = json.dumps(evidence)
        self.strict_rejected(invalid, self.v2(invalid, index))
        for key, value in [('run_id', 'synthetic_other_001'), ('deployed_sha', 'b' * 40), ('record_index', 1)]:
            with self.subTest(key=key):
                bad = copy.deepcopy(v2)
                bad['bindings'][0][key] = value
                self.strict_rejected(raw, bad)


if __name__ == '__main__':
    unittest.main()
