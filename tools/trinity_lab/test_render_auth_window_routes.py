"""Synthetic only: safely distinguish OAuth and supervisor milestones in Render evidence.

No credentials, provider requests, Render calls, patient data, or runtime side effects.
"""
import json
import unittest

import render_window_reconcile as audit


START = "2026-11-03T13:20:00Z"
END = "2026-11-03T13:50:00Z"
STAMP = "2026-11-03T13:28:00.123456789Z"


def request(identity, route, method="GET", status="403"):
    return {
        "id": identity,
        "timestamp": STAMP,
        "labels": [
            {"name": "type", "value": "request"},
            {"name": "method", "value": method},
            {"name": "path", "value": route},
            {"name": "statusCode", "value": status},
        ],
        "message": "clientIP=SYNTHETIC_PRIVATE requestID=SYNTHETIC_PRIVATE",
    }


def result(*rows):
    return audit.reconcile([{"hasMore": False, "logs": list(rows)}], START, END)


class AuthWindowSafetyTests(unittest.TestCase):
    def test_allowlisted_milestones_keep_only_method_route_status_time(self):
        entries = [
            request("a", "/operator/login/callback?code=SYNTHETIC_PRIVATE&state=SYNTHETIC_PRIVATE", status="200"),
            request("b", "/operator/calendar/read/start?state=SYNTHETIC_PRIVATE", method="POST", status="200"),
            request("c", "/oauth/google/callback?code=SYNTHETIC_PRIVATE", status="403"),
            request("d", "/operator/pilot/supervisor?patient=SYNTHETIC_PRIVATE", status="403"),
            request("e", "/operator/pilot/supervisor/start?csrf=SYNTHETIC_PRIVATE", method="POST", status="403"),
        ]
        observed = result(*entries)
        self.assertEqual(
            [(r["method"], r["path"], r["status"]) for r in observed["requests"]],
            [
                ("GET", "/operator/login/callback", 200),
                ("POST", "/operator/calendar/read/start", 200),
                ("GET", "/oauth/google/callback", 403),
                ("GET", "/operator/pilot/supervisor", 403),
                ("POST", "/operator/pilot/supervisor/start", 403),
            ],
        )
        self.assertFalse(observed["m0_proven"])
        encoded = json.dumps(observed)
        self.assertNotIn("SYNTHETIC_PRIVATE", encoded)
        self.assertNotIn("requestID", encoded)
        self.assertNotIn("?code=", encoded)
        self.assertNotIn("?csrf=", encoded)
        self.assertNotIn('"id"', encoded)

    def test_operator_login_400_and_script_200_keep_only_static_route(self):
        # The observed 400 after a tracked URL must not be mistaken for START.
        observed = result(
            request("login", "/operator/login?utm_source=SYNTHETIC_PRIVATE", status="400"),
            request("script", "/operator/login/script?token=SYNTHETIC_PRIVATE", status="200"),
        )
        self.assertEqual(
            [(r["method"], r["path"], r["status"]) for r in observed["requests"]],
            [("GET", "/operator/login", 400),
             ("GET", "/operator/login/script", 200)],
        )
        self.assertFalse(observed["m0_proven"])
        self.assertEqual(observed["coverage"], "not_attested_by_log_cursor")
        exported = json.dumps(observed)
        for forbidden in ("SYNTHETIC_PRIVATE", "utm_source", "token=", '"id"'):
            self.assertNotIn(forbidden, exported)

    def test_login_lookalikes_remain_redacted(self):
        observed = result(
            request("a", "/operator/login/SYNTHETIC_PRIVATE"),
            request("b", "/operator/loginExtra"),
            request("c", "/operator/login%2FSYNTHETIC_PRIVATE"),
            request("d", "/operator/login\nSYNTHETIC_PRIVATE"),
        )
        self.assertEqual(
            [r["path"] for r in observed["requests"]],
            ["[redacted-path]"] * 4,
        )
        self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(observed))

    def test_unknown_and_injected_paths_still_redacted(self):
        entries = [
            request("a", "/operator/pilot/supervisor/SYNTHETIC_PRIVATE"),
            request("b", "//other.example/oauth/google/callback?code=SYNTHETIC_PRIVATE"),
            request("c", "/oauth/google/callback\nSYNTHETIC_PRIVATE"),
            request("d", "/patients/SYNTHETIC_PRIVATE"),
        ]
        observed = result(*entries)
        self.assertEqual([r["path"] for r in observed["requests"]], ["[redacted-path]"] * 4)
        self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(observed))

    def test_same_internal_id_different_sensitive_query_still_rejected(self):
        with self.assertRaisesRegex(ValueError, "^contradictory_duplicate_log$"):
            result(request("same", "/oauth/google/callback?code=SYNTHETIC_A"),
                   request("same", "/oauth/google/callback?code=SYNTHETIC_B"))

    def test_pilot_stop_and_approval_routes_are_safe(self):
        # Distinguish emergency STOP and approval requests from other routes;
        # query/cookie/identity content must never be exported.
        observed = result(
            request("approve", "/operator/pilot/config/approve?csrf=SYNTHETIC_PRIVATE",
                    method="POST", status="200"),
            request("session", "/operator/pilot/config/session?state=SYNTHETIC_PRIVATE",
                    status="403"),
            request("stop", "/operator/pilot/supervisor/stop?token=SYNTHETIC_PRIVATE",
                    method="POST", status="200"),
        )
        self.assertEqual(
            [(r["method"], r["path"], r["status"]) for r in observed["requests"]],
            [("POST", "/operator/pilot/config/approve", 200),
             ("GET", "/operator/pilot/config/session", 403),
             ("POST", "/operator/pilot/supervisor/stop", 200)],
        )
        self.assertFalse(observed["m0_proven"])
        self.assertEqual(observed["coverage"], "not_attested_by_log_cursor")
        serialized = json.dumps(observed)
        for forbidden in ("SYNTHETIC_PRIVATE", "csrf=", "token=", "state=", '"id"'):
            self.assertNotIn(forbidden, serialized)

    def test_pilot_control_route_lookalikes_remain_redacted(self):
        observed = result(
            request("nested", "/operator/pilot/supervisor/stop/SYNTHETIC_PRIVATE"),
            request("prefix", "/operator/pilot/config/approveExtra"),
            request("encoded", "/operator/pilot/config/session%2FSYNTHETIC_PRIVATE"),
            request("newline", "/operator/pilot/supervisor/stop\\nSYNTHETIC_PRIVATE"),
        )
        self.assertEqual(
            [r["path"] for r in observed["requests"]], ["[redacted-path]"] * 4
        )
        self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(observed))


    def test_calendar_consent_start_is_not_supervisor_start(self):
        observed = result(request("calendar", "/operator/calendar/read/start", method="POST", status="200"))
        self.assertEqual(observed["requests"][0]["path"], "/operator/calendar/read/start")
        self.assertNotIn("/operator/pilot/supervisor/start", json.dumps(observed))
        self.assertFalse(observed["m0_proven"])


if __name__ == "__main__":
    unittest.main()
