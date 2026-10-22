"""Strict laboratory Meta inbox: unit tests do not connect to a database."""
import hashlib
import hmac
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from nexus_adaptacao.meta_test_pg_inbox import parse_test_events, persist_test_events

KEY = b"separate-fictional-digest-key-long-enough-1234"
PHONE = "1234567890123456"
CLINIC = "nexus-laboratorio"
SENDER = "5511999991111"
MSG_ID = "wamid.synthetic.01234567890"


def envelope(*, body="NEXUS TESTE", sender=SENDER, phone=PHONE,
             messages=True, status="delivered", recipient=SENDER):
    value = {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": phone}}
    if messages:
        value["messages"] = [{
            "from": sender, "id": MSG_ID, "timestamp": "1792600000",
            "type": "text", "text": {"body": body}}]
    else:
        value["statuses"] = [{"id": MSG_ID, "timestamp": "1792600000",
                              "status": status, "recipient_id": recipient}]
    return {"object": "whatsapp_business_account", "entry": [
        {"changes": [{"field": "messages", "value": value}]}]}


def data(**kw):
    return json.dumps(envelope(**kw), sort_keys=True).encode()


def parse(raw):
    return parse_test_events(raw, clinic_id=CLINIC, digest_key=KEY,
                             test_phone_number_id=PHONE,
                             allowed_test_sender=SENDER)


class ParsingTests(unittest.TestCase):
    def test_explicit_test_text_only_metadata(self):
        rows = parse(data())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], "message")
        self.assertNotIn("NEXUS TESTE", repr(rows))
        self.assertNotIn(SENDER, repr(rows))
        self.assertNotIn(MSG_ID, repr(rows))
        self.assertEqual(len(rows[0][1]), 64)

    def test_status_only_metadata(self):
        rows = parse(data(messages=False))
        self.assertEqual(rows[0][2:4], ("status", "delivered"))
        self.assertNotIn(MSG_ID, repr(rows))

    def test_unapproved_status_recipient_rejected(self):
        with self.assertRaises(PermissionError):
            parse(data(messages=False, recipient="5511888877777"))

    def test_missing_or_malformed_status_recipient_rejected(self):
        for value in (None, "", "not-a-phone", "５５１１９９９９９１１１１"):
            with self.subTest(recipient=value):
                event = envelope(messages=False)
                event["entry"][0]["changes"][0]["value"]["statuses"][0]["recipient_id"] = value
                with self.assertRaises(ValueError):
                    parse(json.dumps(event).encode())

    def test_mixed_valid_and_unapproved_receipts_reject_whole_batch(self):
        event = envelope(messages=False)
        stats = event["entry"][0]["changes"][0]["value"]["statuses"]
        stats.append({**stats[0], "id": "wamid.synthetic.unapproved",
                      "recipient_id": "5511888877777"})
        with self.assertRaises(PermissionError):
            parse(json.dumps(event).encode())

    def test_sensitive_text_rejected(self):
        with self.assertRaises(ValueError):
            parse(data(body="Nome do paciente X, cirurgia amanhã"))

    def test_wrong_test_number_refused(self):
        with self.assertRaises(PermissionError):
            parse(data(phone="9999999999999999"))

    def test_other_valid_sender_denied_even_with_test_text(self):
        with self.assertRaises(PermissionError):
            parse(data(sender="5511888877777"))

    def test_test_sender_configuration_is_required_and_ascii(self):
        for invalid in ("", "5511notphone", "５５１１９９９９９１１１１"):
            with self.subTest(sender=invalid):
                with self.assertRaises(ValueError):
                    parse_test_events(data(), clinic_id=CLINIC,
                                      digest_key=KEY,
                                      test_phone_number_id=PHONE,
                                      allowed_test_sender=invalid)

    def test_wrong_sender_refused(self):
        with self.assertRaises(ValueError):
            parse(data(sender="somebody@example.com"))

    def test_malformed_status_refused(self):
        with self.assertRaises(ValueError):
            parse(data(messages=False, status="unknown"))

    def test_idempotent_key_stable(self):
        self.assertEqual(parse(data())[0][1], parse(data())[0][1])

    def test_duplicate_json_key_refused(self):
        raw=data().replace(b'"object": "whatsapp_business_account"',
            b'"object": "whatsapp_business_account", "object":"whatsapp_business_account"')
        with self.assertRaises(ValueError):
            parse(raw)

    def test_extra_clinical_metadata_is_never_persisted(self):
        obj=envelope()
        obj["entry"][0]["changes"][0]["value"]["contacts"]=[
            {"profile": {"name": "private user"}}]
        rows=parse(json.dumps(obj).encode())
        self.assertNotIn("private user", repr(rows))

    def test_mixed_batch_rejected(self):
        obj=envelope()
        value=obj["entry"][0]["changes"][0]["value"]
        value["statuses"]=[{"id": MSG_ID, "status": "read",
                            "timestamp": "1792600000"}]
        with self.assertRaises(ValueError):
            parse(json.dumps(obj).encode())

    def test_unconfigured_key_refused(self):
        with self.assertRaises(ValueError):
            parse_test_events(data(), clinic_id=CLINIC,
                              digest_key=b"short", test_phone_number_id=PHONE,
                              allowed_test_sender=SENDER)


class _Cursor:
    def __init__(self, *, existing=None):
        self.existing=existing
        self.rowcount=1
        self.commands=[]
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def execute(self, sql, params=()):
        self.commands.append((sql,params))
        if "INSERT INTO" in sql:
            self.rowcount=0 if self.existing is not None else 1
    def fetchone(self):
        return (self.existing,) if self.existing is not None else None


class _Connection:
    def __init__(self, cursor):
        self.cursor_obj=cursor
        self.committed=False
        self.rolled_back=False
    def __enter__(self):
        return self
    def __exit__(self, typ, exc, tb):
        self.committed = typ is None
        self.rolled_back = typ is not None
        return False
    def cursor(self):
        return self.cursor_obj


class PersistenceTests(unittest.TestCase):
    def save(self, rows, conn):
        # Offline CI does not install the optional production DB driver.
        with patch.dict("sys.modules", {"psycopg": SimpleNamespace(
                connect=lambda *_a, **_kw: conn)}):
            return persist_test_events("postgresql://invalid.local/test", rows, now=1792600000)

    def test_commit_before_ack(self):
        conn=_Connection(_Cursor())
        result=self.save(parse(data()), conn)
        self.assertTrue(conn.committed)
        self.assertTrue(result["ack_authorized"])
        self.assertFalse(result["patient_content_stored"])
        self.assertEqual(result["stored"],1)

    def test_duplicate_persists_once(self):
        rows=parse(data())
        conn=_Connection(_Cursor(existing=rows[0][5]))
        result=self.save(rows,conn)
        self.assertEqual((result["stored"],result["duplicates"]),(0,1))

    def test_identity_collision_causes_rollback(self):
        conn=_Connection(_Cursor(existing="0"*64))
        with self.assertRaises(ValueError):
            self.save(parse(data()),conn)
        self.assertTrue(conn.rolled_back)

    def test_missing_dsn_denied(self):
        with self.assertRaises(ValueError):
            persist_test_events("",parse(data()))


if __name__ == "__main__":
    unittest.main()
