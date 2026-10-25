"""Offline synthetic boundary checks; not evidence of operational integration."""
from dataclasses import fields, replace
import unittest

from analyst.command_contract import AnalystCommand, validate_command
from analyst.task_interface import AnalystProfile, AnalystTask
from link.worker_contract import ContractError


class CommandContractTests(unittest.TestCase):
    def setUp(self):
        self.task = AnalystTask("github:owner/repo:128", "review_evidence", "1.0.0")
        self.command = AnalystCommand("message-1", "conversation-1",
                                      "analyst-operational", "skynet",
                                      self.task, 1000, 1100)
        self.authority = dict(
            profile=AnalystProfile("analyst-operational", "1.0.0",
                                   ("review_evidence",)),
            verified_sender_id="analyst-operational",
            authorized_recipient_id="skynet", authorized_task=self.task,
            authorization_valid_from=900, authorization_valid_until=1200, now=1000)

    def validate(self, command=None, **authority):
        return validate_command(self.command if command is None else command,
                                **(self.authority | authority))

    def test_returns_existing_task_without_changing_envelope(self):
        self.assertIs(self.validate(), self.task)
        self.assertIs(self.validate(), self.task)
        other = replace(self.command, message_id="message-2")
        self.assertEqual(other.correlation_id, self.command.correlation_id)
        self.assertIs(self.validate(other), self.task)

    def test_untrusted_identity_cannot_override_host(self):
        for command, authority in (
            (replace(self.command, sender_id="other"), {}),
            (self.command, {"verified_sender_id": "other"}),
            (replace(self.command, recipient_id="other"), {}),
            (self.command, {"authorized_recipient_id": "other"}),
            (replace(self.command, recipient_id="analyst-operational"),
             {"authorized_recipient_id": "analyst-operational"}),
        ):
            with self.subTest(command=command, authority=authority):
                with self.assertRaisesRegex(ContractError, "^command_identity_mismatch$"):
                    self.validate(command, **authority)

    def test_exact_task_activity_and_version_are_authorized_together(self):
        for change in ({"task_id": "another-task"}, {"activity": "diagnose_offline"},
                       {"instruction_version": "2.0.0"}):
            with self.subTest(change=change):
                task = replace(self.task, **change)
                with self.assertRaisesRegex(ContractError, "^command_scope_denied$"):
                    self.validate(replace(self.command, task=task))
        # Even matching host scope cannot expand the versioned profile policy.
        for task in (replace(self.task, activity="send_campaign"),
                     replace(self.task, activity="diagnose_offline"),
                     replace(self.task, instruction_version="2.0.0")):
            with self.subTest(task=task):
                with self.assertRaisesRegex(ContractError, "^command_scope_denied$"):
                    self.validate(replace(self.command, task=task), authorized_task=task)

    def test_validity_boundaries_and_host_scope_narrowing(self):
        self.assertIs(self.validate(now=1099), self.task)
        for authority in ({"now": 999}, {"now": 1100}, {"now": 1201},
                          {"authorization_valid_from": 1001},
                          {"authorization_valid_until": 1099},
                          {"authorization_valid_from": 1200,
                           "authorization_valid_until": 900}):
            with self.subTest(authority=authority):
                with self.assertRaisesRegex(ContractError, "^command_validity_denied$"):
                    self.validate(**authority)

    def test_missing_or_malformed_authority_fails_closed(self):
        for field in self.authority:
            with self.subTest(field=field):
                with self.assertRaises(ContractError):
                    self.validate(**{field: None})
        for field in ("now", "authorization_valid_from", "authorization_valid_until"):
            for value in (True, 1000.0, 0, -1, 2**63):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ContractError):
                        self.validate(**{field: value})

    def test_malformed_envelope_fails_closed_with_safe_codes(self):
        for change in ({"message_id": ""}, {"correlation_id": "bad\nvalue"},
                       {"sender_id": None}, {"recipient_id": "x" * 161},
                       {"task": {}}, {"task": replace(self.task, task_id="")},
                       {"valid_from": True}, {"valid_until": 1100.0},
                       {"valid_until": 1000}, {"valid_until": 999}):
            with self.subTest(change=change):
                with self.assertRaises(ContractError) as error:
                    replace(self.command, **change)
                self.assertRegex(str(error.exception), r"^[a-z_]+$")

    def test_missing_required_dto_fields_raise_safe_contract_error(self):
        # Cover presence only; Morpheus owns the independent mutation suite.
        for target in ("command", "profile", "command_task", "authorized_task"):
            template = {"command": self.command, "profile": self.authority["profile"],
                        "command_task": self.task, "authorized_task": self.task}[target]
            for field in fields(template):
                with self.subTest(target=target, field=field.name):
                    broken = replace(template)
                    object.__delattr__(broken, field.name)
                    command = self.command
                    authority = {}
                    if target == "command":
                        command = broken
                    elif target == "command_task":
                        command = replace(self.command)
                        object.__setattr__(command, "task", broken)
                    else:
                        authority[target] = broken
                    with self.assertRaisesRegex(ContractError, "^missing_command_field$"):
                        self.validate(command, **authority)

    def test_identifier_subclasses_cannot_bypass_exact_host_scope(self):
        class PermissiveString(str):
            def __eq__(self, other):
                return True

            def __ne__(self, other):
                return False

        invalid = PermissiveString("not-authorized")
        for field in ("task_id", "activity", "instruction_version"):
            with self.subTest(task_field=field):
                task = replace(self.task, **{field: invalid})
                with self.assertRaisesRegex(ContractError, "^invalid_command_task$"):
                    self.validate(authorized_task=task)
                with self.assertRaisesRegex(ContractError, "^invalid_command_task$"):
                    replace(self.command, task=task)
        for field in ("agent_id", "instruction_version"):
            with self.subTest(profile_field=field):
                profile = replace(self.authority["profile"], **{field: invalid})
                with self.assertRaisesRegex(ContractError, "^invalid_command_context$"):
                    self.validate(profile=profile)
        for field in ("verified_sender_id", "authorized_recipient_id"):
            with self.subTest(authority_field=field):
                with self.assertRaisesRegex(ContractError, "^invalid_command_context$"):
                    self.validate(**{field: invalid})
        for field in ("message_id", "correlation_id", "sender_id", "recipient_id"):
            with self.subTest(command_field=field):
                with self.assertRaisesRegex(ContractError, "^invalid_command_identifier$"):
                    replace(self.command, **{field: invalid})


if __name__ == "__main__":
    unittest.main()
