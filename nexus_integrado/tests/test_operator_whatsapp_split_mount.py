"""Focused split-host composition: real HMAC, fake I/O, no provider or DB."""
import hashlib
import hmac
import importlib
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import meta_webhook_application as host
from nexus_adaptacao import operator_whatsapp_send as sender


class OperatorSplitMountTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "NEXUS_META_PROBE_ENABLED": "1",
            "NEXUS_META_APP_SECRET": "synthetic-app-secret-" + "x" * 32,
            "NEXUS_META_CLINIC_PHONE_IDS_JSON": json.dumps({"fictional-test": sender.TEST_PHONE_ID}),
        }
        self.raw = json.dumps({"object": "whatsapp_business_account", "entry": [{
            "changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "metadata": {"phone_number_id": sender.TEST_PHONE_ID},
                "statuses": [{"id": "wamid.synthetic", "status": "delivered",
                              "recipient_id": "5511900000001"}],
            }}]}]}).encode()
        self.no_io = Mock(side_effect=AssertionError("No real I/O permitted"))
        for target in ("socket.socket", "socket.create_connection", "psycopg.connect"):
            guard = patch(target, self.no_io)
            guard.start()
            self.addCleanup(guard.stop)

    def request(self, path=host.PATH, method="POST", raw=None, signature=None):
        raw = self.raw if raw is None else raw
        if signature is None:
            signature = "sha256=" + hmac.new(self.env["NEXUS_META_APP_SECRET"].encode(),
                                               raw, hashlib.sha256).hexdigest()
        environ = {"PATH_INFO": path, "REQUEST_METHOD": method, "QUERY_STRING": "",
                   "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(raw)),
                   "wsgi.input": io.BytesIO(raw), "HTTP_X_HUB_SIGNATURE_256": signature}
        response = {}
        with patch.dict(os.environ, self.env, clear=True):
            response["body"] = b"".join(host.application(environ, lambda status, headers:
                response.update(status=status, headers=dict(headers))))
        return response

    def test_request_module_import_has_no_startup_even_with_migration_gate(self):
        with patch.dict(os.environ, {"NEXUS_OPERATOR_WHATSAPP_MIGRATE": "1",
                                     "NEXUS_OPERATOR_WHATSAPP_ENABLED": "1"}, clear=True), \
             patch.object(sender, "migrate_if_enabled", self.no_io), \
             patch.object(sender, "_connect", self.no_io), \
             patch.object(sender, "_post_once", self.no_io):
            importlib.reload(host)
        self.no_io.assert_not_called()
        self.assertIs(sender, host._operator_whatsapp)

    def test_exact_sender_routes_forward_same_objects_without_migration(self):
        for path in sender.ROUTES:
            environ = {"PATH_INFO": path}; start = Mock(); result = [b"synthetic"]
            with patch.object(sender, "application", return_value=result) as forward, \
                 patch.object(sender, "migrate_if_enabled", self.no_io):
                self.assertIs(result, host.application(environ, start))
            forward.assert_called_once_with(environ, start, os.environ)
        with patch.object(sender, "application", self.no_io):
            self.assertEqual("404 Not Found", self.request(sender.SEND_PATH + "/")["status"])
        self.no_io.assert_not_called()

    def test_sender_absent_off_nonliteral_gate_returns_503_without_io(self):
        for gate in (None, "0", "true", "yes"):
            if gate is not None:
                self.env["NEXUS_OPERATOR_WHATSAPP_ENABLED"] = gate
            for path in sender.ROUTES:
                with patch.object(sender, "_connect", self.no_io), \
                     patch.object(sender, "_post_once", self.no_io), \
                     patch.object(sender, "migrate_if_enabled", self.no_io):
                    result = self.request(path)
                self.assertEqual("503 Service Unavailable", result["status"])
                self.assertEqual("disabled", json.loads(result["body"])["error"])
                self.assertEqual("no-store", result["headers"]["Cache-Control"])
        self.no_io.assert_not_called()

    def test_matched_receipt_is_observed_only_after_real_hmac_and_clinic_validation(self):
        order = []
        original = host.inspect_signed_webhook
        def inspect(*args, **kwargs):
            result = original(*args, **kwargs)
            order.append("verified")
            return result
        def record(raw, clinic, env):
            self.assertEqual(["verified"], order)
            self.assertEqual(self.raw, raw)
            self.assertEqual("fictional-test", clinic)
            self.assertIs(os.environ, env)
            order.append("recorded")
            return True
        with patch.object(host, "inspect_signed_webhook", side_effect=inspect), \
             patch.object(sender, "record_verified_statuses", side_effect=record) as observer, \
             patch.object(sender, "_post_once", self.no_io), \
             patch.object(sender, "migrate_if_enabled", self.no_io):
            result = self.request()
        self.assertEqual("200 OK", result["status"])
        self.assertEqual(b"ok", result["body"])
        self.assertEqual(["verified", "recorded"], order)
        observer.assert_called_once()
        self.no_io.assert_not_called()

    def test_rejected_signature_json_or_clinic_never_reaches_receipt_observer(self):
        cases = [(self.raw, "", "403 Forbidden"),
                 (self.raw, "sha256=" + "0" * 64, "403 Forbidden"),
                 (self.raw.replace(sender.TEST_PHONE_ID.encode(), b"99999999"), None, "403 Forbidden"),
                 (self.raw.replace(b'"object":', b'"object":"duplicate","object":'), None, "400 Bad Request")]
        with patch.object(sender, "record_verified_statuses", self.no_io):
            for raw, signature, expected in cases:
                self.assertEqual(expected, self.request(raw=raw, signature=signature)["status"])
        self.no_io.assert_not_called()

    def test_unmatched_receipt_and_observer_failure_keep_legacy_fail_closed(self):
        for observer in (Mock(return_value=False), Mock(side_effect=RuntimeError("synthetic"))):
            with patch.object(sender, "record_verified_statuses", observer), \
                 patch.object(sender, "_post_once", self.no_io):
                result = self.request()
            self.assertEqual("503 Service Unavailable", result["status"])
            self.assertEqual(b"inbox_not_ready", result["body"])
            observer.assert_called_once()
        self.no_io.assert_not_called()

    def test_disabled_receipt_observer_preserves_existing_default(self):
        with patch.object(sender, "_connect", self.no_io), patch.object(sender, "_post_once", self.no_io):
            result = self.request()
        self.assertEqual("503 Service Unavailable", result["status"])
        self.assertEqual(b"inbox_not_ready", result["body"])
        self.no_io.assert_not_called()

    def test_foreign_recipient_envelopes_are_not_consumed_by_operator_sender(self):
        self.env["NEXUS_OPERATOR_WHATSAPP_ENABLED"] = "1"
        config = {"clinic": "fictional-test", "phone": sender.TEST_PHONE_ID,
                  "recipient": "5511900000001", "key": b"synthetic-key-for-receipt-tests"}
        for variant in ("entries", "changes", "statuses", "messages"):
            payload = json.loads(self.raw)
            entry = payload["entry"][0]
            change = entry["changes"][0]
            value = change["value"]
            value["statuses"][0]["recipient_id"] = "5511900000002"
            if variant == "entries":
                payload["entry"].append(entry.copy())
            elif variant == "changes":
                entry["changes"].append(change.copy())
            elif variant == "statuses":
                value["statuses"].append({**value["statuses"][0], "recipient_id": "5511900000002"})
            else:
                value["messages"] = [{"id": "wamid.pilot", "type": "text",
                                      "text": {"body": "synthetic pilot"}}]
            with patch.object(sender, "_config", return_value=config), \
                 patch.object(sender, "_connect", self.no_io), \
                 patch.object(sender, "_post_once", self.no_io):
                result = self.request(raw=json.dumps(payload).encode())
            self.assertEqual("503 Service Unavailable", result["status"])
            self.assertEqual(b"inbox_not_ready", result["body"])
        self.no_io.assert_not_called()

    def test_legacy_startup_owns_migration_and_exports_request_only_callable(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(sender, "_connect", self.no_io), patch.object(sender, "_post_once", self.no_io):
            startup = importlib.import_module("nexus_adaptacao.meta_webhook_wsgi")
            with patch.object(sender, "migrate_if_enabled", wraps=sender.migrate_if_enabled) as migrate:
                importlib.reload(startup)
            migrate.assert_called_once_with(os.environ)
        self.assertIs(sender, startup._operator_whatsapp)
        self.assertIs(host.application, startup.application)
        self.no_io.assert_not_called()

    def test_migration_requires_literal_opt_in_and_enabled_sender(self):
        with patch.object(sender, "_connect", self.no_io):
            for migrate in (None, "0", "true", "yes"):
                env = {"NEXUS_OPERATOR_WHATSAPP_ENABLED": "1"}
                if migrate is not None:
                    env["NEXUS_OPERATOR_WHATSAPP_MIGRATE"] = migrate
                sender.migrate_if_enabled(env)
            sender.migrate_if_enabled({"NEXUS_OPERATOR_WHATSAPP_MIGRATE": "1"})
        self.no_io.assert_not_called()


if __name__ == "__main__":
    unittest.main()
