"""Recovery readiness tests: never START, send, mutate, or bypass auth."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.operator_pilot_scope_pg import ScopedOperatorHostBuilder
from nexus_adaptacao.operator_supervisor_wsgi import _readiness, READINESS


class _Cursor:
    def __init__(self, row):
        self.row=row
        self.sql=[]
    def execute(self, sql, args=None):
        self.sql.append((sql,args))
    def fetchone(self):
        return self.row
    def close(self):
        pass


class _Connection:
    def __init__(self,row):
        self.cursor_obj=_Cursor(row)
    def cursor(self):
        return self.cursor_obj
    def __enter__(self):
        return self
    def __exit__(self, typ, exc, traceback):
        return False
    def close(self):
        pass


def _context(now):
    return OperatorContext(
        session_id="a"*32,operator_id="operator",clinic_id="nexus-piloto",
        calendar_id="calendar",expected_google_account="private@example.test",
        csrf_token="b"*32,expires_at=now+timedelta(hours=4))


class RecoveryReadinessTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,3,20,0,tzinfo=timezone.utc)
        self.context=_context(self.now)
        self.window=(self.now+timedelta(minutes=15),
                     self.now+timedelta(minutes=135),7200,"safe_run_1234",self.now)
        self.connections=[]
        def connect():
            con=_Connection(self.window)
            self.connections.append(con)
            return con
        self.builder=object.__new__(ScopedOperatorHostBuilder)
        self.builder._connect=connect
        self.builder._admission=None
        self.builder._reader=Mock()
        self.builder._reader._resolve.return_value=self.context
        self.environ={"wsgi.url_scheme":"https","HTTP_HOST":"example.test",
                      "HTTP_COOKIE":"synthetic_private_cookie"}
        self.privileges=patch(
            "nexus_adaptacao.family_pilot_receipts.require_reply_privileges")
        self.privilege_check=self.privileges.start()
        self.addCleanup(self.privileges.stop)

    def test_preliminary_pass_is_not_start_authorization_and_only_reads(self):
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "preliminary_checks_passed")
        self.assertEqual(len(self.connections),2)
        for con in self.connections:
            for sql,args in con.cursor_obj.sql:
                self.assertTrue(sql.startswith(("SET TRANSACTION READ ONLY","SELECT ")),sql)
        self.privilege_check.assert_called_once()
        self.builder._reader.check_read_authorization.assert_called_once()

    def test_missing_authority_or_window_fails_closed(self):
        self.builder._reader._resolve.side_effect=PermissionError("private")
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "session_unavailable")
        self.assertEqual(self.connections,[])
        self.builder._reader._resolve.side_effect=None
        self.builder._reader.check_read_authorization.side_effect=ValueError("private")
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "calendar_read_authorization_unavailable")
        self.builder._reader.check_read_authorization.side_effect=None
        self.window=None
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "pilot_window_unavailable")

    def test_fence_never_claimed_ready_without_reconciliation(self):
        self.builder._admission=object()
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "fence_requires_private_reconciliation")
        self.assertEqual(self.connections,[])
        self.builder._reader.check_read_authorization.assert_not_called()
        self.privilege_check.assert_not_called()

    def test_expired_or_open_window_does_not_allow_start(self):
        self.window=(self.now-timedelta(minutes=1),
                     self.now+timedelta(minutes=119),7200,"safe_run_1234",self.now)
        self.assertEqual(self.builder.readiness(self.environ,self.context),
                         "pilot_window_unavailable")

    def test_protected_endpoint_reports_no_start_authority(self):
        control=Mock()
        control._origin="https://example.test"
        control._resolver.return_value=self.context
        control._builder=self.builder
        accepted={"REQUEST_METHOD":"GET","QUERY_STRING":"",
                  "wsgi.url_scheme":"https","HTTP_HOST":"example.test",
                  "HTTP_COOKIE":"synthetic_private_cookie"}
        statuses=[]
        result=json.loads(b"".join(_readiness(control,accepted,
                lambda status,headers:statuses.append(status))))
        self.assertEqual(statuses,["200 OK"])
        self.assertEqual(result["gate"],"preliminary_checks_passed")
        self.assertFalse(result["start_authorized"])
        self.assertFalse(result["supervisor_started"])
        self.assertTrue(result["readiness_checked"])

        statuses.clear()
        forbidden=accepted | {"QUERY_STRING":"code=SECRET"}
        result=json.loads(b"".join(_readiness(control,forbidden,
                lambda status,headers:statuses.append(status))))
        self.assertEqual(statuses,["403 Forbidden"])
        self.assertEqual(result,{"error":"operator_required"})
        self.assertEqual(READINESS,"/operator/pilot/supervisor/readiness")


    def test_rejects_cross_origin_method_query_and_session_before_database(self):
        control=Mock()
        control._origin="https://example.test"
        control._resolver.return_value=self.context
        control._builder=self.builder
        accepted={"REQUEST_METHOD":"GET","QUERY_STRING":"",
                  "wsgi.url_scheme":"https","HTTP_HOST":"example.test",
                  "HTTP_COOKIE":"synthetic_private_cookie"}
        for changes in (
            {"REQUEST_METHOD":"POST"},
            {"QUERY_STRING":"utm_source=tracker"},
            {"wsgi.url_scheme":"http"},
            {"HTTP_HOST":"other.test"},
        ):
            with self.subTest(changes=changes):
                results=[]
                body=b"".join(_readiness(control,accepted|changes,
                    lambda status,headers:results.append((status,dict(headers)))))
                self.assertEqual(results[0][0],"403 Forbidden")
                self.assertEqual(json.loads(body),{"error":"operator_required"})
        control._resolver.assert_not_called()
        self.assertEqual(self.connections,[])
        control._resolver.side_effect=PermissionError("private session")
        results=[]
        body=b"".join(_readiness(control,accepted,
            lambda status,headers:results.append((status,dict(headers)))))
        self.assertEqual(results[0][0],"403 Forbidden")
        self.assertEqual(json.loads(body),{"error":"operator_required"})
        self.assertEqual(self.connections,[])
        self.privilege_check.assert_not_called()

    def test_response_prevents_caching_and_never_exposes_binding(self):
        control=Mock()
        control._origin="https://example.test"
        control._resolver.return_value=self.context
        control._builder=self.builder
        accepted={"REQUEST_METHOD":"GET","QUERY_STRING":"",
                  "wsgi.url_scheme":"https","HTTP_HOST":"example.test",
                  "HTTP_COOKIE":"synthetic_private_cookie"}
        responses=[]
        body=b"".join(_readiness(control,accepted,
            lambda status,headers:responses.append((status,dict(headers)))))
        self.assertEqual(responses[0][0],"200 OK")
        headers=responses[0][1]
        self.assertEqual(headers.get("Cache-Control"),"no-store")
        self.assertEqual(headers.get("Referrer-Policy"),"no-referrer")
        for secret in ("private@example.test","synthetic_private_cookie","nexus-piloto","safe_run_1234"):
            self.assertNotIn(secret,body.decode())
        self.assertFalse(json.loads(body)["start_authorized"])


if __name__=="__main__":
    unittest.main()
