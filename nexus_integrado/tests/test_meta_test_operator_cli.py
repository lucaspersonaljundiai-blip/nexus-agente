"""Offline-only CLI controls: no real Meta traffic and no database connection."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import meta_test_operator_cli as cli


class MetaTestOperatorCliTests(unittest.TestCase):
    @staticmethod
    def call(arguments=(), *, env=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = cli.main(list(arguments), env={} if env is None else env)
        return result, output.getvalue()

    def test_default_is_read_only_without_env_or_external_calls(self):
        with patch.object(cli, "send_operator_approved_test_reply") as send:
            code, text = self.call()
        self.assertEqual(code, 0)
        result = json.loads(text)
        self.assertFalse(result["sandbox_inbox_enabled"])
        self.assertFalse(result["automatic_patient_replies_enabled"])
        self.assertFalse(result["credentials_rotated_verified"])
        send.assert_not_called()

    def test_status_contains_no_private_values(self):
        secrets = {
            "NEXUS_META_APP_SECRET": "S"*48,
            "NEXUS_META_VERIFY_TOKEN": "V"*48,
            "NEXUS_META_EVENT_DIGEST_KEY": "K"*48,
            "NEXUS_META_POSTGRES_DSN": "postgresql://user:PRIVATEPASSWORD@host/test",
            "NEXUS_META_ALLOWED_TEST_SENDER": "5511999998888",
            "NEXUS_META_TEST_PHONE_NUMBER_ID": "1368227223044885",
        }
        code, output = self.call(env=secrets)
        self.assertEqual(code, 0)
        report = json.loads(output)
        self.assertTrue(report["test_number_pinned"])
        self.assertTrue(report["signature_secret_present"])
        self.assertTrue(report["database_url_present"])
        for secret in ("S"*48, "V"*48, "K"*48, "PRIVATEPASSWORD",
                       "5511999998888"):
            self.assertNotIn(secret, output)

    def test_family_dispatch_switches_are_not_reported_as_disabled(self):
        env = {"NEXUS_META_FAMILY_PILOT_ENABLED": "1",
               "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
               "NEXUS_META_FAMILY_SEND_APPROVED": "1"}
        with patch.object(cli, "send_operator_approved_test_reply") as send:
            code, output = self.call(env=env)
        report = json.loads(output)
        self.assertEqual(code, 0)
        self.assertTrue(report["automatic_patient_replies_enabled"])
        self.assertTrue(report["family_reply_dispatch_enabled"])
        self.assertFalse(report["one_shot_reply_enabled"])
        self.assertFalse(report["family_test_role_pinned"])
        self.assertFalse(report["webhook_route_enabled"])
        self.assertEqual(report["automatic_reply_runtime_status"], "not_verified")
        self.assertEqual(report["automatic_reply_status_scope"], "family_lab_dispatch_flags_only")
        self.assertFalse(report["family_contact_consent_verified"])
        self.assertFalse(report["actual_meta_delivery_verified"])
        send.assert_not_called()

    def test_each_family_dispatch_switch_is_required_and_strict(self):
        keys = ("NEXUS_META_FAMILY_PILOT_ENABLED",
                "NEXUS_META_FAMILY_PILOT_SEND_ENABLED",
                "NEXUS_META_FAMILY_SEND_APPROVED")
        fields = ("family_pilot_inbound_enabled", "family_pilot_send_enabled",
                  "family_send_operator_approved")
        for key, field in zip(keys, fields):
            for value in (None, "0", "true", "1 "):
                with self.subTest(key=key, value=value):
                    env = dict.fromkeys(keys, "1")
                    if value is None:
                        env.pop(key)
                    else:
                        env[key] = value
                    report = cli.status_only(env)
                    self.assertFalse(report[field])
                    self.assertFalse(report["family_reply_dispatch_enabled"])
                    self.assertFalse(report["automatic_patient_replies_enabled"])

    def test_one_shot_and_role_do_not_enable_family_dispatch(self):
        report = cli.status_only({"NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
                                  "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1",
                                  "NEXUS_FAMILY_SEND_ALLOWED_ROLE": "PAI"})
        self.assertTrue(report["one_shot_reply_enabled"])
        self.assertTrue(report["operator_approval_enabled"])
        self.assertTrue(report["family_test_role_pinned"])
        self.assertFalse(report["family_reply_dispatch_enabled"])
        self.assertFalse(report["automatic_patient_replies_enabled"])

    def test_family_diagnostic_does_not_reveal_role_or_mutate_environment(self):
        env = {"NEXUS_META_FAMILY_PILOT_ENABLED": "1",
               "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
               "NEXUS_META_FAMILY_SEND_APPROVED": "1",
               "NEXUS_FAMILY_SEND_ALLOWED_ROLE": "private-unknown-role"}
        before = dict(env)
        _, output = self.call(env=env)
        self.assertEqual(env, before)
        self.assertNotIn("private-unknown-role", output)
        report = json.loads(output)
        self.assertFalse(report["family_test_role_pinned"])
        # Configured dispatch is distinct from valid credentials/role/consent.
        self.assertTrue(report["family_reply_dispatch_enabled"])

    def test_send_without_explicit_phrase_is_blocked(self):
        with patch.object(cli, "send_operator_approved_test_reply") as send:
            code, output = self.call(["--send"],
                env={ "NEXUS_META_PROBE_ENABLED": "1",
                     "NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
                     "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1" })
        self.assertEqual(code, 2)
        self.assertIn("BLOQUEADO", output)
        send.assert_not_called()

    def test_phrase_without_lab_enabled_is_blocked(self):
        with patch.object(cli, "send_operator_approved_test_reply") as send:
            code, _ = self.call(["--send", "--confirm",
                                 "NEXUS-TESTE-ENVIO-UNICO"])
        self.assertEqual(code, 2)
        send.assert_not_called()

    def test_core_preflight_still_blocks_when_outbound_gate_is_off(self):
        code, output = self.call(
            ["--send", "--confirm", "NEXUS-TESTE-ENVIO-UNICO"],
            env={"NEXUS_META_PROBE_ENABLED": "1",
                 "NEXUS_META_SANDBOX_ACK": "0"})
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", output)

    def test_accepted_is_not_claimed_as_delivered(self):
        with patch.object(cli, "send_operator_approved_test_reply",
                          return_value={"provider_accepted": True}) as send:
            code, output = self.call(
                ["--send", "--confirm", "NEXUS-TESTE-ENVIO-UNICO"],
                env={ "NEXUS_META_PROBE_ENABLED": "1",
                     "NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
                     "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1" })
        self.assertEqual(code, 0)
        self.assertIn("entrega nao comprovada", output)
        send.assert_called_once()

    def test_uncertain_result_forbids_retry(self):
        with patch.object(cli, "send_operator_approved_test_reply",
                          return_value={"provider_accepted": False}):
            code, output = self.call(
                ["--send", "--confirm", "NEXUS-TESTE-ENVIO-UNICO"],
                env={ "NEXUS_META_PROBE_ENABLED": "1",
                     "NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
                     "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1" })
        self.assertEqual(code, 3)
        self.assertIn("nao reenviar", output)

    def test_exception_does_not_leak_internal_error_or_secrets(self):
        with patch.object(cli, "send_operator_approved_test_reply",
                          side_effect=RuntimeError("sensitive-credential")):
            code, output = self.call(
                ["--send", "--confirm", "NEXUS-TESTE-ENVIO-UNICO"],
                env={ "NEXUS_META_PROBE_ENABLED": "1",
                     "NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
                     "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1" })
        self.assertEqual(code, 2)
        self.assertIn("BLOQUEADO", output)
        self.assertNotIn("sensitive-credential", output)


if __name__ == "__main__":
    unittest.main()
