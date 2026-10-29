"""No external Meta send or database activity; validate fictional pilot inputs."""
from contextlib import ExitStack, contextmanager
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao import family_pilot_send_once as sender

PHONE = "1368227223044885"
PATIENT = "5511987654321"


@contextmanager
def forbid_real_io():
    """Block libpq and sockets; caught I/O attempts must still fail the test."""
    with ExitStack() as stack:
        guards = [stack.enter_context(patch(target, side_effect=AssertionError(
            "No real I/O in pilot fixture"))) for target in (
                "psycopg.connect", "psycopg.Connection.connect",
                "socket.socket", "socket.create_connection")]
        try:
            yield
        finally:
            for guard in guards:
                guard.assert_not_called()


@contextmanager
def offline_service_connection(connect):
    """Replace only storage acquisition, preserving real pilot transactions."""
    from nexus_adaptacao import google_service_scram_pg as service
    with forbid_real_io(), patch.object(service, "connect_service", side_effect=connect) as factory:
        yield factory


def event(*, sender_id=PATIENT, text="NEXUS PILOTO", identity="wamid.demo001",
          status=None):
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": PHONE},
    }
    if status is None:
        value["messages"] = [{"from": sender_id,"id":identity,
                                "type":"text","text":{"body":text}}]
    else:
        value["statuses"] = [{"recipient_id":sender_id,"id":identity,
                               "status":status}]
    return json.dumps({
        "object":"whatsapp_business_account",
        "entry":[{"changes":[{"field":"messages","value":value}]}],
    },separators=(",",":")).encode()


class FamilyPilotParserTests(unittest.TestCase):
    def test_status_only(self):
        found=p._parse(event(status="delivered"),phone_id=PHONE)
        self.assertEqual(found["kind"],"status")
        self.assertIsNone(found["body"])

    def test_regular_pilot_text(self):
        found=p._parse(event(text=" NEXUS PILOTO "),phone_id=PHONE)
        self.assertEqual(found["body"],"NEXUS PILOTO")
        self.assertEqual(found["sender"],PATIENT)

    def test_bad_phone_rejected(self):
        with self.assertRaises(PermissionError):
            p._parse(event(),phone_id="1234567890123")

    def test_long_unstructured_text_rejected(self):
        with self.assertRaises(ValueError):
            p._parse(event(text="x"*201),phone_id=PHONE)

    def test_digests_not_plaintext(self):
        key=b"fictitious-digest-key-long-long-long-000"
        self.assertNotIn(PATIENT,p._digest(key,"family_contact","clinic",PATIENT))

    def test_pilot_never_autosends_by_default(self):
        with self.assertRaises(PermissionError):
            sender.send_prepared_reply_once({},
                 clinic_id="clinic",sender=PATIENT,event_digest="0"*64)

    def test_fake_sender_does_not_trigger_external_call(self):
        env={
            "NEXUS_META_FAMILY_PILOT_ENABLED":"1",
            "NEXUS_META_FAMILY_PILOT_SEND_ENABLED":"1",
            "NEXUS_META_FAMILY_SEND_APPROVED":"1",
            "NEXUS_FAMILY_SEND_ALLOWED_ROLE":"PAI",
        }
        db = Mock()
        with patch.dict("sys.modules", {"psycopg": SimpleNamespace(connect=db)}), \
                patch.object(sender.urllib.request, "build_opener") as transport, \
                self.assertRaisesRegex(ValueError, "Invalid pilot sender"):
            sender.send_prepared_reply_once(env,
                 clinic_id="clinic",sender="external-url",event_digest="0"*64)
        db.assert_not_called()
        transport.assert_not_called()

    def test_unapproved_roles_are_denied_before_database_or_transport(self):
        for role in (None, "", "ESPOSA", "MAE", "IRMA", "MEDICO", "pai"):
            with self.subTest(role=role):
                env = {
                    "NEXUS_META_FAMILY_PILOT_ENABLED": "1",
                    "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
                    "NEXUS_META_FAMILY_SEND_APPROVED": "1",
                }
                if role is not None:
                    env["NEXUS_FAMILY_SEND_ALLOWED_ROLE"] = role
                db = Mock()
                with patch.dict("sys.modules", {"psycopg": SimpleNamespace(connect=db)}), \
                        patch.object(sender.urllib.request, "build_opener") as transport, \
                        self.assertRaisesRegex(PermissionError, "target role not authorized"):
                    sender.send_prepared_reply_once(env, clinic_id="clinic",
                                                    sender=PATIENT, event_digest="0"*64)
                db.assert_not_called()
                transport.assert_not_called()

    def test_slot_count_is_fictional(self):
        self.assertEqual(len(p.SLOTS),5)
        self.assertEqual(len(set(x[0] for x in p.SLOTS)),5)


if __name__ == "__main__":
    unittest.main()
