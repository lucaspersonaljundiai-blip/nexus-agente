"""Synthetic regression tests; no application import or network side effects."""
from __future__ import annotations

import unittest

from audit_pilot_offer_ttl_wiring import audit, git_blob_sha, inspect_source

ENGINE = b"def ingest_pilot_message(*, offer_ttl_seconds=None):\n    pass\n"


def receiver(argument: str) -> bytes:
    return ("def endpoint():\n    return ingest_pilot_message(" + argument + ")\n").encode()


class WiringAuditTests(unittest.TestCase):
    def test_missing_ttl_with_none_default_is_blocked(self):
        result = inspect_source(receiver("raw=b'fake'"), ENGINE)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reason"], "receiver_omits_ttl_engine_defaults_none")
        self.assertEqual(result["missing_ttl_lines"], [2])

    def test_approved_literal_is_only_static_not_operational_proof(self):
        result = inspect_source(receiver("offer_ttl_seconds=300"), ENGINE)
        self.assertEqual(result["status"], "SOURCE_300_WIRED")
        self.assertFalse(result["operational_e2e_proven"])

    def test_180_literal_is_blocked(self):
        result = inspect_source(receiver("offer_ttl_seconds=180"), ENGINE)
        self.assertEqual(result["reason"], "wrong_explicit_ttl")

    def test_dynamic_env_requires_runtime_proof(self):
        result = inspect_source(receiver("offer_ttl_seconds=ttl_from_env"), ENGINE)
        self.assertEqual(result["status"], "NEEDS_RUNTIME_PROOF")

    def test_splat_requires_runtime_proof(self):
        result = inspect_source(receiver("**kwargs"), ENGINE)
        self.assertEqual(result["status"], "NEEDS_RUNTIME_PROOF")

    def test_all_calls_must_conform(self):
        src = receiver("offer_ttl_seconds=300") + receiver("raw=b'bad'")
        result = inspect_source(src, ENGINE)
        self.assertEqual(result["status"], "BLOCKED")

    def test_tampered_receiver_is_blocked(self):
        good = receiver("offer_ttl_seconds=300")
        result = audit(good + b"# tampered\n", ENGINE, git_blob_sha(good),
                       git_blob_sha(ENGINE))
        self.assertEqual(result["reason"], "source_blob_mismatch")

    def test_never_executes_module_side_effect(self):
        dangerous = ENGINE + b"raise RuntimeError('MUST NOT RUN')\n"
        result = inspect_source(receiver("offer_ttl_seconds=300"), dangerous)
        self.assertEqual(result["status"], "SOURCE_300_WIRED")


if __name__ == "__main__":
    unittest.main()
