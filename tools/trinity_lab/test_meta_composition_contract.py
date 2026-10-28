"""Synthetic-only regression cases; no NEXUS imports, credentials or HTTP."""
from __future__ import annotations

import unittest

from meta_composition_contract import inspect_sources


ENTRY = '''\
from . import operator_whatsapp_send as _operator_whatsapp
_operator_whatsapp.migrate_if_enabled({})
def application(environ, start_response):
    if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:
        return _operator_whatsapp.application(environ, start_response, {})
    inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})
    if _operator_whatsapp.record_verified_statuses(b"payload", inspected["clinic_id"], {}):
        return [b"ok"]
    return [b"other"]
'''
SENDER = '''\
ROUTES = frozenset(("/operator/whatsapp/send", "/operator/whatsapp/status"))
def migrate_if_enabled(env): pass
def record_verified_statuses(raw, clinic, env): return False
def application(environ, start_response, env): return [b"ok"]
'''


class ContractChecks(unittest.TestCase):
    def test_monolithic_valid_shape(self):
        self.assertTrue(all(inspect_sources(ENTRY, "", SENDER).values()))

    def test_split_entry_handler(self):
        starter = "from . import operator_whatsapp_send as _operator_whatsapp\n_operator_whatsapp.migrate_if_enabled({})"
        handler = ENTRY.replace("_operator_whatsapp.migrate_if_enabled({})", "")
        self.assertTrue(all(inspect_sources(starter, handler, SENDER).values()))

    def test_missing_sender(self):
        self.assertFalse(inspect_sources(ENTRY, "", "")["sender_contract"])

    def test_missing_import(self):
        self.assertFalse(inspect_sources(ENTRY.replace("from . import operator_whatsapp_send as _operator_whatsapp", ""), "", SENDER)["sender_import"])

    def test_no_startup_migration(self):
        self.assertFalse(inspect_sources(ENTRY.replace("_operator_whatsapp.migrate_if_enabled({})", ""), "", SENDER)["startup_migration"])

    def test_dispatch_must_be_under_operator_route(self):
        source = ENTRY.replace('environ.get("PATH_INFO") in _operator_whatsapp.ROUTES', 'environ.get("PATH_INFO") == "/unrelated"')
        self.assertFalse(inspect_sources(source, "", SENDER)["operator_dispatch"])

    def test_missing_receipt(self):
        source = ENTRY.replace("_operator_whatsapp.record_verified_statuses", "not_a_receipt")
        self.assertFalse(inspect_sources(source, "", SENDER)["signed_receipt_order"])

    def test_receipt_before_inspection(self):
        line = '    inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})\n'
        source = ENTRY.replace(line, "")
        source = source.replace('    return [b"other"]', line + '    return [b"other"]')
        self.assertFalse(inspect_sources(source, "", SENDER)["signed_receipt_order"])

    def test_invalid_syntax_fails_closed(self):
        self.assertFalse(any(inspect_sources("def broken(:", "", SENDER).values()))

    def test_sender_import_nested_in_unused_function_is_not_startup_import(self):
        source = ENTRY.replace(
            "from . import operator_whatsapp_send as _operator_whatsapp",
            "def unused():\n    from . import operator_whatsapp_send as _operator_whatsapp",
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["sender_import"])

    def test_nested_decoy_application_is_not_wsgi_entrypoint(self):
        before, body = ENTRY.split("def application(environ, start_response):", 1)
        source = before + "def unused():\n    def application(environ, start_response):" \
            + "".join("    " + line + "\n" for line in body.splitlines())
        checks = inspect_sources(source, "", SENDER)
        self.assertFalse(checks["operator_dispatch"])
        self.assertFalse(checks["signed_receipt_order"])

    def test_migration_hidden_in_unreachable_if_is_not_startup_call(self):
        source = ENTRY.replace(
            "_operator_whatsapp.migrate_if_enabled({})",
            "if False:\n    _operator_whatsapp.migrate_if_enabled({})",
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["startup_migration"])

    def test_no_sender_import_in_comments(self):
        source = ENTRY.replace("from . import operator_whatsapp_send as _operator_whatsapp", "# from . import operator_whatsapp_send as _operator_whatsapp")
        self.assertFalse(inspect_sources(source, "", SENDER)["sender_import"])


    def test_dead_verifier_is_not_receipt_authorization(self):
        source = ENTRY.replace(
            '    inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})',
            '    if False:\n        inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["signed_receipt_order"])

    def test_uninvoked_verifier_helper_is_not_receipt_authorization(self):
        source = ENTRY.replace(
            '    inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})',
            '    def never_called():\n        return inspect_signed_webhook(b"payload", "sig", "secret", {})',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["signed_receipt_order"])

    def test_dead_route_branch_is_not_dispatch(self):
        source = ENTRY.replace(
            '    if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:\n'
            '        return _operator_whatsapp.application(environ, start_response, {})',
            '    if False:\n'
            '        if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:\n'
            '            return _operator_whatsapp.application(environ, start_response, {})',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["operator_dispatch"])

    def test_unused_dispatch_helper_under_route_is_not_dispatch(self):
        source = ENTRY.replace(
            '        return _operator_whatsapp.application(environ, start_response, {})',
            '        def never_called():\n'
            '            return _operator_whatsapp.application(environ, start_response, {})\n'
            '        return [b"not_a_dispatch"]',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["operator_dispatch"])

    def test_unreachable_true_else_does_not_prove_signed_receipt(self):
        source = ENTRY.replace(
            '    inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})',
            '    if True:\n        pass\n    else:\n'
            '        inspected = inspect_signed_webhook(b"payload", "sig", "secret", {})',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["signed_receipt_order"])

    def test_unreachable_true_else_does_not_prove_operator_dispatch(self):
        source = ENTRY.replace(
            '    if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:\n'
            '        return _operator_whatsapp.application(environ, start_response, {})',
            '    if True:\n        pass\n    else:\n'
            '        if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:\n'
            '            return _operator_whatsapp.application(environ, start_response, {})',
        )
        self.assertFalse(inspect_sources(source, "", SENDER)["operator_dispatch"])

    def test_split_handler_does_not_inherit_wsgi_sender_import(self):
        starter = "from . import operator_whatsapp_send as _operator_whatsapp\n_operator_whatsapp.migrate_if_enabled({})"
        handler = ENTRY.replace(
            "from . import operator_whatsapp_send as _operator_whatsapp\n", ""
        ).replace("_operator_whatsapp.migrate_if_enabled({})\n", "")
        checks = inspect_sources(starter, handler, SENDER)
        self.assertFalse(checks["sender_import"])
        self.assertFalse(checks["operator_dispatch"])
        self.assertFalse(checks["signed_receipt_order"])

    def test_split_wsgi_migration_does_not_inherit_handler_sender_import(self):
        starter = "_operator_whatsapp.migrate_if_enabled({})"
        handler = ENTRY.replace("_operator_whatsapp.migrate_if_enabled({})\n", "")
        checks = inspect_sources(starter, handler, SENDER)
        self.assertFalse(checks["sender_import"])
        self.assertFalse(checks["startup_migration"])

if __name__ == "__main__":
    unittest.main()
