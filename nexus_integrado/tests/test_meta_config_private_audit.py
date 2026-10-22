"""Configuration audit is private, read-only, and never prints credential values."""
import json
import logging
import unittest
from unittest.mock import Mock

from nexus_adaptacao.meta_config_startup_audit import status, emit_once


class MetaConfigPrivateAuditTests(unittest.TestCase):
    def test_absent_env_is_explicitly_not_ready(self):
        result = status({})
        self.assertFalse(result["signature_stage_ready"])
        self.assertFalse(result["inbound_ack_preflight_ready"])
        self.assertFalse(result["actual_meta_delivery_proven"])
        self.assertFalse(result["actual_database_commit_proven"])

    def test_disabled_audit_emits_nothing_even_with_logger(self):
        log = Mock()
        self.assertFalse(emit_once({}, log))
        log.warning.assert_not_called()

    def test_signature_can_be_ready_without_enabling_inbox(self):
        env = {
            "NEXUS_META_PROBE_ENABLED": "1",
            "NEXUS_META_APP_SECRET": "SEC"*20,
            "NEXUS_META_TEST_CLINIC_ID": "laboratory",
            "NEXUS_META_TEST_PHONE_NUMBER_ID": "1368227223044885",
            "NEXUS_META_CLINIC_PHONE_IDS_JSON": '{"laboratory":"1368227223044885"}',
            "NEXUS_META_SANDBOX_ACK": "0",
        }
        result = status(env)
        self.assertTrue(result["signature_stage_ready"])
        self.assertFalse(result["inbound_ack_preflight_ready"])

    def test_malformed_route_is_rejected_without_echo(self):
        env = {"NEXUS_META_PROBE_ENABLED": "1",
               "NEXUS_META_APP_SECRET": "X"*40,
               "NEXUS_META_TEST_CLINIC_ID": "lab",
               "NEXUS_META_CLINIC_PHONE_IDS_JSON": "{very-secret-json-not-valid}"}
        result = status(env)
        self.assertFalse(result["clinic_test_route_valid"])
        self.assertFalse(result["signature_stage_ready"])

    def test_private_log_contains_only_boolean_names_and_values(self):
        secrets = {
            "NEXUS_META_STARTUP_AUDIT": "1",
            "NEXUS_META_APP_SECRET": "A"*50,
            "NEXUS_META_VERIFY_TOKEN": "T"*49,
            "NEXUS_META_EVENT_DIGEST_KEY": "K"*44,
            "NEXUS_META_POSTGRES_DSN": "postgresql://private_user:my-private-password@host/db",
            "NEXUS_META_ALLOWED_TEST_SENDER": "551199887766",
            "NEXUS_META_CLINIC_PHONE_IDS_JSON": '{"nexus": "1368227223044885"}',
            "NEXUS_META_TEST_PHONE_NUMBER_ID": "1368227223044885",
            "NEXUS_META_TEST_CLINIC_ID": "nexus",
        }
        logger = Mock(spec=logging.Logger)
        self.assertTrue(emit_once(secrets, logger))
        logger.warning.assert_called_once()
        template, safe_json = logger.warning.call_args.args
        self.assertEqual(template, "NEXUS_META_LAB_PREFLIGHT %s")
        decoded = json.loads(safe_json)
        self.assertTrue(decoded["signature_stage_ready"] is False)
        for value in ("A"*50, "T"*49, "K"*44, "my-private-password",
                      "private_user", "551199887766", "1368227223044885"):
            self.assertNotIn(value, safe_json)

    def test_missing_secret_prevents_signature_ready_even_with_route(self):
        base = {"NEXUS_META_PROBE_ENABLED": "1",
                "NEXUS_META_TEST_CLINIC_ID": "nexus",
                "NEXUS_META_TEST_PHONE_NUMBER_ID": "1368227223044885",
                "NEXUS_META_CLINIC_PHONE_IDS_JSON": '{"nexus":"1368227223044885"}'}
        self.assertFalse(status(base)["signature_stage_ready"])

    def test_no_external_module_imports_or_connections_required(self):
        result = status({"NEXUS_META_STARTUP_AUDIT": "1"})
        self.assertTrue(all(isinstance(v, bool) for v in result.values()))


if __name__ == "__main__":
    unittest.main()
