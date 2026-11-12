"""Synthetic offline regression for the private Render build drift preflight."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import trinity_private_build_guard as guard

SAFE = "pip install -r nexus_integrado/requirements-hosted-demo.txt && python scripts/activate_private_pilot_role.py"
SECRET = "SYNTHETIC_PAIR_ID_MUST_NOT_BE_PRINTED"


def sample(**updates):
    payload = {
        "expected_build_command": SAFE,
        "effective_build_command": SAFE,
        "expected_auto_deploy": "off",
        "effective_auto_deploy": "off",
    }
    payload.update(updates)
    return payload


def invoke(raw):
    stdin, stdout = io.StringIO(raw), io.StringIO()
    with patch("sys.stdin", stdin), contextlib.redirect_stdout(stdout):
        code = guard.main()
    return code, json.loads(stdout.getvalue()), stdout.getvalue()


class GuardTests(unittest.TestCase):
    def test_equal_safe_commands_do_not_authorize_build(self):
        code, result, _ = invoke(json.dumps(sample()))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "configuration_consistent")
        self.assertTrue(result["approved_private_build_command"])
        self.assertFalse(result["build_or_sync_authorized"])
        self.assertTrue(result["manual_review_and_separate_authorization_required"])

    def test_extra_browser_pairing_is_detected_and_redacted(self):
        extra = " && python scripts/authorize_private_pilot_browser.py --pair-id " + SECRET
        code, result, printed = invoke(json.dumps(sample(effective_build_command=SAFE + extra)))
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "configuration_drift")
        self.assertTrue(result["temporary_browser_authorization_detected"])
        self.assertFalse(result["commands_match_exactly"])
        self.assertNotIn(SECRET, printed)
        self.assertNotIn("--pair-id", printed)

    def test_identical_but_unsafe_commands_are_blocked(self):
        command = SAFE + " && python scripts/authorize_private_pilot_browser.py"
        code, result, _ = invoke(json.dumps(sample(expected_build_command=command,
                                                   effective_build_command=command)))
        self.assertEqual(code, 1)
        self.assertTrue(result["commands_match_exactly"])
        self.assertTrue(result["temporary_browser_authorization_detected"])

    def test_quoted_helper_name_detected_even_when_commands_match(self):
        command = SAFE + ' && python scripts/authori"ze_private_pilot_browser.py"'
        code, result, printed = invoke(json.dumps(sample(
            expected_build_command=command, effective_build_command=command)))
        self.assertEqual(code, 1)
        self.assertTrue(result["commands_match_exactly"])
        self.assertTrue(result["temporary_browser_authorization_detected"])
        self.assertFalse(result["build_or_sync_authorized"])
        self.assertNotIn(command, printed)

    def test_quoted_or_escaped_helper_name_in_effective_command_is_redacted(self):
        for helper in ('authorize_private_pilot_bro"w"ser.py',
                       'authorize_private_pilot_bro\\wser.py'):
            with self.subTest(helper=helper):
                command = SAFE + " && python scripts/" + helper + " --pair-id " + SECRET
                code, result, printed = invoke(json.dumps(sample(
                    effective_build_command=command)))
                self.assertEqual(code, 1)
                self.assertTrue(result["temporary_browser_authorization_detected"])
                self.assertFalse(result["commands_match_exactly"])
                self.assertNotIn(SECRET, printed)
                self.assertNotIn(helper, printed)

    def test_whitespace_difference_fails_closed(self):
        code, result, _ = invoke(json.dumps(sample(effective_build_command=SAFE + " ")))
        self.assertEqual(code, 1)
        self.assertFalse(result["commands_match_exactly"])

    def test_auto_deploy_not_off_blocks(self):
        code, result, _ = invoke(json.dumps(sample(effective_auto_deploy="on")))
        self.assertEqual(code, 1)
        self.assertFalse(result["effective_auto_deploy_off"])

    def test_non_off_expected_deploy_is_invalid(self):
        code, result, _ = invoke(json.dumps(sample(expected_auto_deploy="on")))
        self.assertEqual(code, 2)
        self.assertEqual(result["error"], "invalid_snapshot")

    def test_duplicate_json_keys_fail_closed_without_echo(self):
        raw = '{"expected_build_command":"'+SECRET+'","expected_build_command":"safe",' \
              '"effective_build_command":"safe","expected_auto_deploy":"off","effective_auto_deploy":"off"}'
        code, result, printed = invoke(raw)
        self.assertEqual(code, 2)
        self.assertFalse(result["build_or_sync_authorized"])
        self.assertNotIn(SECRET, printed)

    def test_extra_unknown_fields_fail_closed(self):
        code, result, printed = invoke(json.dumps(sample(extra_private_value=SECRET)))
        self.assertEqual(code, 2)
        self.assertEqual(result["error"], "invalid_snapshot")
        self.assertNotIn(SECRET, printed)

    def test_oversized_json_fails_closed(self):
        code, result, _ = invoke(" " * 16385)
        self.assertEqual(code, 2)
        self.assertEqual(result["error"], "invalid_snapshot")

    def test_nulled_command_fails_closed(self):
        code, result, _ = invoke(json.dumps(sample(effective_build_command=None)))
        self.assertEqual(code, 2)
        self.assertEqual(result["error"], "invalid_snapshot")

    def test_parser_disallows_nan(self):
        raw = json.dumps(sample()).replace('"off"}', 'NaN}')
        code, result, _ = invoke(raw)
        self.assertEqual(code, 2)
        self.assertEqual(result["error"], "invalid_snapshot")


    def test_identical_dynamic_shell_commands_are_rejected(self):
        for changed in (SAFE + ' && python scripts/authorize_${HELPER}.py',
                        SAFE + ' && python scripts/authorize_private_pilot_bro*ser.py',
                        SAFE + ' && python "$SYNTHETIC_COMMAND"',
                        SAFE.replace('activate_private_pilot_role.py', 'activate_private_pilot_ro?e.py')):
            with self.subTest(changed=changed):
                code, result, printed = invoke(json.dumps(sample(
                    expected_build_command=changed, effective_build_command=changed)))
                self.assertEqual(code, 1)
                self.assertTrue(result['commands_match_exactly'])
                self.assertFalse(result['approved_private_build_command'])
                self.assertFalse(result['build_or_sync_authorized'])
                self.assertNotIn(changed, printed)

    def test_identical_unreviewed_benign_command_is_rejected(self):
        new_command = SAFE + ' && echo done'
        code, result, _ = invoke(json.dumps(sample(
            expected_build_command=new_command, effective_build_command=new_command)))
        self.assertEqual(code, 1)
        self.assertFalse(result['approved_private_build_command'])

    def test_literal_approved_template_can_only_pass_with_off(self):
        code, result, _ = invoke(json.dumps(sample(
            expected_build_command=SAFE, effective_build_command=SAFE,
            effective_auto_deploy='on')))
        self.assertEqual(code, 1)
        self.assertTrue(result['approved_private_build_command'])
        self.assertFalse(result['effective_auto_deploy_off'])


if __name__ == "__main__":
    unittest.main()
