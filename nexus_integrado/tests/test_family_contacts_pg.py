"""Offline parser checks for WhatsApp family contact enrollment; no phone stored."""
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_contacts_pg as reg

CLINIC = "nexus-lab"
PHONE = "1368227223044885"
OWNER = "5511991111111"
KEY = b"fictional-owner-registration-hmac-key-123456789"

def envelope(body, sender=OWNER, msg_id="wamid.sample-abc12345"):
    return json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"phone_number_id": PHONE},
            "messages": [{"id": msg_id, "from": sender,
                          "type": "text", "text": {"body": body}}],
        }}]}],
    }, separators=(",", ":")).encode()


def parse(body, **kw):
    args = dict(owner=OWNER, phone_id=PHONE,
                clinic_id=CLINIC, digest_key=KEY)
    args.update(kw)
    return reg.parse_owner_command(envelope(body), **args)


class FamilyRegistrationTests(unittest.TestCase):
    def test_five_roles_supported_and_contacts_absent_from_result(self):
        for role in ("PAI", "ESPOSA", "MAE", "IRMA", "MEDICO"):
            with self.subTest(role=role):
                x = parse("NEXUS CADASTRAR " + role + " 5511988887777")
                self.assertEqual(x["role"], role)
                self.assertEqual(len(x["contact_digest"]), 64)
                self.assertNotIn("5511988887777", repr(x))
                self.assertNotIn("contact", str(x["action"]))
                self.assertEqual(x["action"], "register")

    def test_status_command_does_not_store_phone(self):
        x = parse("NEXUS PARTICIPANTES")
        self.assertEqual(x["action"], "status")
        self.assertIsNone(x["contact_digest"])

    def test_owner_cannot_claim_a_family_role(self):
        with self.assertRaises(PermissionError):
            parse("NEXUS CADASTRAR PAI " + OWNER)

    def test_not_registration_falls_back_to_legacy(self):
        with self.assertRaises(reg.NotFamilyCommand):
            parse("NEXUS TESTE")

    def test_admin_reject_other_sender(self):
        with self.assertRaises(PermissionError):
            reg.parse_owner_command(envelope(
                "NEXUS CADASTRAR PAI 5511988887777",
                sender="5511912345678"), owner=OWNER, phone_id=PHONE,
                clinic_id=CLINIC, digest_key=KEY)

    def test_no_contacts_cards_or_free_text_accepted(self):
        for text in (
                "NEXUS CADASTRAR PAI fulano",
                "NEXUS CADASTRAR PAI +5511988887777",
                "NEXUS CADASTRAR PAI 11988887777",
                "NEXUS CADASTRAR OUTRO 5511988887777"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)

    def test_digest_changes_per_clinic_and_role_is_not_phone(self):
        a = parse("NEXUS CADASTRAR PAI 5511988887777")
        b = parse("NEXUS CADASTRAR PAI 5511988887777",
                  clinic_id="another-fake-clinic")
        self.assertNotEqual(a["contact_digest"], b["contact_digest"])
        self.assertNotEqual(a["command_digest"], b["command_digest"])

    def test_exact_message_collision_uses_distinct_digest(self):
        a = parse("NEXUS CADASTRAR MAE 5511988887777")
        b = parse("NEXUS CADASTRAR MAE 5511988887778")
        self.assertEqual(a["event_digest"], b["event_digest"])
        self.assertNotEqual(a["command_digest"], b["command_digest"])

    def test_no_network_or_database_in_parser(self):
        with patch.object(reg, "persist_owner_command") as persist:
            x = parse("NEXUS CADASTRAR IRMA 5511988887777")
            persist.assert_not_called()
            self.assertEqual(x["role"], "IRMA")


if __name__ == "__main__":
    unittest.main()
