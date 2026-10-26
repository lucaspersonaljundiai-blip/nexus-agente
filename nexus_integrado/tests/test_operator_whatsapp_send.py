"""Focused regression with real SQLite transactions and mocked Meta HTTP only."""
import io
import hashlib
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from nexus_adaptacao import operator_whatsapp_send as sender


class Cursor:
    def __init__(self, connection):
        self.cursor = connection.cursor()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.cursor.close()
    def execute(self, sql, args=()):
        self.cursor.execute(sql.replace("%s", "?"), args)
    @property
    def rowcount(self):
        return self.cursor.rowcount
    def fetchone(self):
        return self.cursor.fetchone()
    def fetchall(self):
        return self.cursor.fetchall()


class Connection:
    def __init__(self, connection):
        self.connection = connection
    def cursor(self):
        return Cursor(self.connection)


class OperatorSenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "test.db")
        self.env = {
            "NEXUS_OPERATOR_WHATSAPP_ENABLED": "1",
            "NEXUS_OPERATOR_WHATSAPP_MIGRATE": "1",
            "NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO": "5511900000001",
            "NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256": hashlib.sha256(("operator-fixture-" + "x" * 40).encode()).hexdigest(),
            "NEXUS_META_TEST_CLINIC_ID": "fictional-test",
            "NEXUS_META_TEST_PHONE_NUMBER_ID": sender.TEST_PHONE_ID,
            "NEXUS_META_ACCESS_TOKEN": "meta-fixture-" + "x" * 40,
            "NEXUS_META_GRAPH_VERSION": "v99.0",
            "NEXUS_META_POSTGRES_DSN": "postgresql://offline-fixture",
            "NEXUS_META_EVENT_DIGEST_KEY": "digest-fixture-" + "x" * 40,
            "NEXUS_META_CLINIC_PHONE_IDS_JSON": json.dumps({"fictional-test": sender.TEST_PHONE_ID}),
        }
        self.doc = {"request_id": "greeting-fixture-001", "to": self.env["NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO"],
                    "text": "Olá! Mensagem inteiramente fictícia."}
        self.config = sender._config(self.env)
        self.patcher = patch.object(sender, "_connect", self.connect)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        sender.migrate_if_enabled(self.env)
        self.network_guard = patch.object(sender.urllib.request, "build_opener", side_effect=AssertionError("unexpected network"))
        self.network_guard.start()
        self.addCleanup(self.network_guard.stop)

    @contextmanager
    def connect(self, config):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            yield Connection(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def request(self, document=None, *, auth=True, path=sender.SEND_PATH, method="POST", raw=None, query=""):
        body = raw if raw is not None else json.dumps(document or self.doc).encode()
        environ = {"PATH_INFO": path, "REQUEST_METHOD": method, "CONTENT_TYPE": "application/json",
                   "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body), "QUERY_STRING": query}
        if auth:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + "operator-fixture-" + "x" * 40
        response = []
        data = b"".join(sender.application(environ, lambda status, headers: response.append(status), self.env))
        return response[0], json.loads(data)

    def receipt(self, state="delivered", provider_id="wamid.fake001", recipient=None, error=None):
        entry = {"id": provider_id, "recipient_id": recipient or self.doc["to"], "status": state}
        if error:
            entry["errors"] = [{"code": error}]
        return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": sender.TEST_PHONE_ID}, "statuses": [entry]}}]}]}).encode()

    def test_unauthorized_disabled_wrong_target_and_bad_json_never_send(self):
        with patch.object(sender, "_post_once") as post:
            self.assertEqual(self.request(auth=False)[0], "401 Unauthorized")
            self.assertEqual(self.request({**self.doc, "to": "5511900000002"})[0], "403 Forbidden")
            self.assertEqual(self.request(raw=b'{"request_id":"one","request_id":"two"}')[0], "400 Bad Request")
            self.env["NEXUS_OPERATOR_WHATSAPP_ENABLED"] = "0"
            self.assertEqual(self.request()[0], "503 Service Unavailable")
            post.assert_not_called()

    def test_text_and_method_validation(self):
        for text in ("", "   ", "x" * 4097, "hello\0world"):
            self.assertEqual(self.request({**self.doc, "text": text})[0], "400 Bad Request")
        self.assertEqual(self.request(method="GET")[0], "405 Method Not Allowed")
        self.assertEqual(self.request(query="to=other")[0], "400 Bad Request")

    def test_one_send_replay_and_payload_conflict(self):
        with patch.object(sender, "_post_once", return_value=("accepted", "wamid.fake001", None)) as post:
            first = self.request()[1]
            replay = self.request()[1]
            conflict = self.request({**self.doc, "text": "different"})
        self.assertTrue(first["provider_accepted"])
        self.assertFalse(first["delivery_confirmed"])
        self.assertEqual(replay["external_attempts_this_call"], 0)
        self.assertEqual(conflict[0], "409 Conflict")
        self.assertEqual(post.call_count, 1)

    def test_concurrent_identical_requests_call_provider_once(self):
        barrier = Barrier(2)
        def run():
            barrier.wait()
            return sender.send_once(self.config, self.doc)
        with patch.object(sender, "_post_once", return_value=("accepted", "wamid.fake001", None)) as post:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(run) for _ in range(2)]
                results = [f.result() for f in futures]
        self.assertEqual(sum(x["external_attempts_this_call"] for x in results), 1)
        self.assertEqual(post.call_count, 1)

    def test_unknown_and_rejected_are_never_retried(self):
        for state, code in (("unknown", None), ("rejected", 131030)):
            doc = {**self.doc, "request_id": "fixture-" + state}
            with patch.object(sender, "_post_once", return_value=(state, None, code)) as post:
                first = sender.send_once(self.config, doc)
                replay = sender.send_once(self.config, doc)
            self.assertEqual(first["state"], state)
            self.assertEqual(first["provider_error_code"], code)
            self.assertEqual(replay["external_attempts_this_call"], 0)
            self.assertEqual(post.call_count, 1)

    def test_early_receipt_and_late_failure_preserve_delivery(self):
        def provider(config, document):
            self.assertFalse(sender.record_verified_statuses(self.receipt(), config["clinic"], self.env))
            return "accepted", "wamid.fake001", None
        with patch.object(sender, "_post_once", side_effect=provider):
            first = sender.send_once(self.config, self.doc)
        self.assertTrue(first["delivery_confirmed"])
        self.assertTrue(sender.record_verified_statuses(self.receipt("failed", error=131047), self.config["clinic"], self.env))
        self.assertEqual(sender.status(self.config, self.doc["request_id"])["state"], "delivered")
        sender.record_verified_statuses(self.receipt("read"), self.config["clinic"], self.env)
        self.assertTrue(sender.status(self.config, self.doc["request_id"])["read_confirmed"])

    def test_wrong_receipt_identity_and_clinic_never_confirm_delivery(self):
        with patch.object(sender, "_post_once", return_value=("accepted", "wamid.fake001", None)):
            sender.send_once(self.config, self.doc)
        for raw, clinic in ((self.receipt(recipient="5511900000002"), self.config["clinic"]),
                            (self.receipt(), "another-clinic"),
                            (self.receipt(provider_id="wamid.unrelated"), self.config["clinic"])):
            self.assertFalse(sender.record_verified_statuses(raw, clinic, self.env))
        self.assertFalse(sender.status(self.config, self.doc["request_id"])["delivery_confirmed"])

    def test_failed_receipt_reports_provider_error(self):
        with patch.object(sender, "_post_once", return_value=("accepted", "wamid.fake001", None)):
            sender.send_once(self.config, self.doc)
        sender.record_verified_statuses(self.receipt("failed", error=131047), self.config["clinic"], self.env)
        result = sender.status(self.config, self.doc["request_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["provider_error_code"], 131047)
        self.assertFalse(result["delivery_confirmed"])

    def test_missing_schema_blocks_before_transport(self):
        with sqlite3.connect(self.path) as connection:
            connection.execute("DROP TABLE nexus_operator_whatsapp_attempts")
        with patch.object(sender, "_post_once") as post:
            self.assertEqual(self.request()[0], "503 Service Unavailable")
            post.assert_not_called()

    def test_crash_after_provider_acceptance_cannot_resend(self):
        original = self.connect
        counter = [0]
        @contextmanager
        def fail_second(config):
            counter[0] += 1
            if counter[0] == 2:
                raise RuntimeError("simulated storage outage after external send")
            with original(config) as conn:
                yield conn
        with patch.object(sender, "_connect", fail_second), patch.object(
                sender, "_post_once", return_value=("accepted", "wamid.fake001", None)) as post:
            first = sender.send_once(self.config, self.doc)
            replay = sender.send_once(self.config, self.doc)
        self.assertEqual(first["state"], "reconciliation_required")
        self.assertTrue(first["provider_accepted"])
        self.assertEqual(replay["external_attempts_this_call"], 0)
        self.assertEqual(post.call_count, 1)

    def test_get_status_has_no_external_side_effect(self):
        with patch.object(sender, "_post_once") as post:
            code, result = self.request(path=sender.STATUS_PATH, method="GET", query="request_id=" + self.doc["request_id"])
        self.assertEqual(code, "200 OK")
        self.assertEqual(result["state"], "not_attempted")
        post.assert_not_called()

    def test_transport_payload_and_provider_acceptance(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return None
            def read(self, size): return b'{"messages":[{"id":"wamid.fake001"}]}'
        with patch.object(sender.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = Response()
            result = sender._post_once(self.config, self.doc)
        self.assertEqual(result, ("accepted", "wamid.fake001", None))
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://graph.facebook.com/v99.0/" + sender.TEST_PHONE_ID + "/messages")
        self.assertEqual(json.loads(request.data)["text"]["body"], self.doc["text"])
        self.assertEqual(json.loads(request.data)["to"], self.doc["to"])
        self.assertIsNone(sender._NoRedirect().redirect_request(None, None, 302, None, None, "https://example.invalid"))

    def test_provider_rejection_and_timeout_are_sanitized(self):
        error = urllib.error.HTTPError("https://graph.facebook.com", 400, "ignored", {},
                                      io.BytesIO(b'{"error":{"code":190,"message":"SECRET"}}'))
        for failure, expected in ((error, ("rejected", None, 190)),
                                  (TimeoutError("SECRET"), ("unknown", None, None))):
            with patch.object(sender.urllib.request, "build_opener") as opener:
                opener.return_value.open.side_effect = failure
                self.assertEqual(sender._post_once(self.config, self.doc), expected)


if __name__ == "__main__":
    unittest.main()
