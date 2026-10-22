"""ASGI Meta HTTPS preflight: raw duplicate headers + streaming, no live ACK."""
import asyncio
import hashlib
import hmac
import unittest
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_preflight_asgi import MetaWebhookPreflightASGI
from test_meta_webhook_http_contract import fixture,SECRET,VERIFY,PHONE,PATH

HOST=b"callback.nexus-example.com"


class StrictMetaASGIPreflightTests(unittest.TestCase):
    def setUp(self):
        self.app=MetaWebhookPreflightASGI(
            public_host=HOST.decode(),verify_token=VERIFY,
            app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE})

    @staticmethod
    def make_app(*,get=False,**changes):
        kwargs=dict(public_host=HOST.decode(),verify_token=VERIFY,
                    app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE},
                    enable_test_get=get)
        kwargs.update(changes)
        return MetaWebhookPreflightASGI(**kwargs)

    def send_request(self, *, app=None, method="POST", body=None,
                     signature=None, headers=None, scope_overrides=None,
                     events=None):
        original,original_sig=fixture()
        raw=original if body is None else body
        sig=original_sig if signature is None else signature
        if headers is None:
            headers=[
                (b"host",HOST),
                (b"content-type",b"application/json"),
                (b"content-length",str(len(raw)).encode()),
                (b"x-hub-signature-256",sig.encode()),
            ]
        scope={
            "type":"http","scheme":"https","method":method,
            "path":PATH,"raw_path":PATH.encode(),"root_path":"",
            "headers":headers,"query_string":b"",
            "nexus.trusted_tls_edge":True,
        }
        if scope_overrides:
            scope.update(scope_overrides)
        pending=list(events if events is not None else [
            {"type":"http.request","body":raw,"more_body":False}])
        output=[]
        async def receive():
            if pending:
                return pending.pop(0)
            return {"type":"http.disconnect"}
        async def send(message):
            output.append(message)
        asyncio.run((app or self.app)(scope,receive,send))
        self.assertEqual(len(output),2)
        self.assertEqual(output[0]["type"],"http.response.start")
        self.assertEqual(output[1]["type"],"http.response.body")
        return output[0]["status"], output[1]["body"],dict(output[0]["headers"])

    def test_01_valid_signature_still_no_ack(self):
        status,body,headers=self.send_request()
        self.assertEqual(status,503)
        self.assertEqual(body,b"inbound_not_ready")
        self.assertEqual(headers[b"retry-after"],b"60")

    def test_02_valid_streaming_two_frames_still_no_ack(self):
        raw,_=fixture()
        first={"type":"http.request","body":raw[:20],"more_body":True}
        last={"type":"http.request","body":raw[20:],"more_body":False}
        status,_,_=self.send_request(events=[first,last])
        self.assertEqual(status,503)

    def test_03_duplicate_signature_header_blocked(self):
        raw,sig=fixture()
        headers=[(b"host",HOST),(b"content-type",b"application/json"),
                 (b"content-length",str(len(raw)).encode()),
                 (b"x-hub-signature-256",sig.encode()),
                 (b"x-hub-signature-256",sig.encode())]
        self.assertEqual(self.send_request(headers=headers)[0],400)

    def test_04_duplicate_host_header_blocked(self):
        raw,sig=fixture()
        headers=[(b"host",HOST),(b"host",b"evil.example.com"),
                 (b"content-type",b"application/json"),
                 (b"content-length",str(len(raw)).encode()),
                 (b"x-hub-signature-256",sig.encode())]
        self.assertEqual(self.send_request(headers=headers)[0],400)

    def test_05_duplicate_content_length_blocked(self):
        raw,sig=fixture()
        headers=[(b"host",HOST),(b"content-type",b"application/json"),
                 (b"content-length",str(len(raw)).encode()),
                 (b"content-length",b"1"),
                 (b"x-hub-signature-256",sig.encode())]
        self.assertEqual(self.send_request(headers=headers)[0],400)

    def test_06_http_or_missing_edge_attestation_blocked(self):
        for altered in ({"scheme":"http"},{"nexus.trusted_tls_edge":False},
                        {"nexus.trusted_tls_edge":None},
                        {"nexus.trusted_tls_edge":"true"},
                        {"nexus.trusted_tls_edge":1}):
            with self.subTest(value=altered):
                self.assertEqual(self.send_request(scope_overrides=altered)[0],403)

    def test_07_untrusted_forwarded_headers_blocked(self):
        raw,sig=fixture()
        base=[(b"host",HOST),(b"content-type",b"application/json"),
              (b"content-length",str(len(raw)).encode()),
              (b"x-hub-signature-256",sig.encode())]
        for name in (b"forwarded",b"x-forwarded-proto",b"x-forwarded-for",
                     b"x-real-ip",b"transfer-encoding",b"content-encoding",
                     b"cookie",b"authorization",b"proxy-authorization",
                     b"expect",b"upgrade",b"origin",b"te"):
            with self.subTest(name=name):
                self.assertEqual(self.send_request(
                    headers=base+[(name,b"mock")])[0],403)

    def test_08_encoded_or_mismatched_raw_path_blocked(self):
        for changed in ({"raw_path":b"/integrations/meta/%77ebhook"},
                        {"path":PATH+"/"},{"root_path":"/proxy"},
                        {"raw_path":None},{"raw_path":PATH.encode()+b"/"},
                        {"path":"//integrations/meta/webhook"}):
            with self.subTest(value=changed):
                self.assertEqual(self.send_request(
                    scope_overrides=changed)[0],404)

    def test_09_host_mismatch_blocked(self):
        raw,sig=fixture()
        for host in (b"wrong.example.com",HOST+b":443",b"localhost"):
            h=[(b"host",host),(b"content-type",b"application/json"),
               (b"content-length",str(len(raw)).encode()),
               (b"x-hub-signature-256",sig.encode())]
            with self.subTest(host=host):
                self.assertEqual(self.send_request(headers=h)[0],404)

    def test_10_wrong_hmac_or_signed_tampering_blocked(self):
        self.assertEqual(self.send_request(signature="sha256="+"0"*64)[0],403)
        raw,sig=fixture()
        self.assertEqual(self.send_request(body=raw+b" ",signature=sig)[0],403)

    def test_11_missing_or_noncanonical_hmac_blocked(self):
        raw,_=fixture()
        base=[(b"host",HOST),(b"content-type",b"application/json"),
              (b"content-length",str(len(raw)).encode())]
        for missing in ("missing","bad","short"):
            h=list(base)
            if missing=="bad":
                h.append((b"x-hub-signature-256",b"bad"))
            elif missing=="short":
                h.append((b"x-hub-signature-256",b"sha256=1"))
            with self.subTest(missing=missing):
                self.assertEqual(self.send_request(headers=h)[0],403)

    def test_12_content_type_exact(self):
        raw,sig=fixture()
        for value in (b"text/plain",b"application/json; charset=utf-8",
                      b"APPLICATION/JSON",b""):
            h=[(b"host",HOST),(b"content-type",value),
               (b"content-length",str(len(raw)).encode()),
               (b"x-hub-signature-256",sig.encode())]
            with self.subTest(value=value):
                self.assertEqual(self.send_request(headers=h)[0],415)

    def test_13_content_length_malformed(self):
        raw,sig=fixture()
        for value in (None,b"",b"0",b"00",b"00100",b"1.0",b"-4",b"NaN",
                      b"9999999",b" 100"):
            h=[(b"host",HOST),(b"content-type",b"application/json"),
               (b"x-hub-signature-256",sig.encode())]
            if value is not None:
                h.append((b"content-length",value))
            with self.subTest(value=value):
                self.assertEqual(self.send_request(headers=h)[0],411)

    def test_14_declared_oversize_blocked_before_receive(self):
        raw,sig=fixture()
        h=[(b"host",HOST),(b"content-type",b"application/json"),
           (b"content-length",b"65537"),
           (b"x-hub-signature-256",sig.encode())]
        self.assertEqual(self.send_request(headers=h)[0],413)

    def test_15_streaming_actual_oversize_blocked(self):
        raw,sig=fixture()
        events=[{"type":"http.request","body":b"x"*65536,"more_body":True},
                {"type":"http.request","body":b"z","more_body":False}]
        h=[(b"host",HOST),(b"content-type",b"application/json"),
           (b"content-length",str(65536).encode()),
           (b"x-hub-signature-256",sig.encode())]
        self.assertEqual(self.send_request(headers=h,events=events)[0],413)

    def test_16_truncated_body_rejected(self):
        raw,sig=fixture()
        events=[{"type":"http.request","body":raw[:10],"more_body":False}]
        self.assertEqual(self.send_request(events=events)[0],400)

    def test_17_disconnected_body_rejected(self):
        self.assertEqual(self.send_request(
            events=[{"type":"http.disconnect"}])[0],400)

    def test_18_bad_asgi_event_rejected(self):
        for event in ({},None,{"type":"websocket.receive"},
                      {"type":"http.request","body":"str","more_body":False},
                      {"type":"http.request","body":b"x","more_body":1}):
            with self.subTest(event=event):
                self.assertEqual(self.send_request(events=[event])[0],400)

    def test_19_too_many_zero_length_stream_frames_rejected(self):
        events=[{"type":"http.request","body":b"","more_body":True}]*129
        self.assertEqual(self.send_request(events=events)[0],400)

    def test_20_bad_nested_json_does_not_ack(self):
        bad=b'{"object":"whatsapp_business_account","object":"x","entry":[]}'
        sig="sha256="+hmac.new(SECRET,bad,hashlib.sha256).hexdigest()
        self.assertEqual(self.send_request(body=bad,signature=sig)[0],400)

    def test_21_cross_clinic_provider_id_denied(self):
        raw,sig=fixture(phone="987654321098765")
        self.assertEqual(self.send_request(body=raw,signature=sig)[0],403)

    def test_22_query_on_post_denied(self):
        self.assertEqual(self.send_request(
            scope_overrides={"query_string":b"token=sensitive"})[0],400)

    def test_23_get_disabled_by_default(self):
        query=urlencode({"hub.mode":"subscribe",
            "hub.verify_token":VERIFY,"hub.challenge":"00045"}).encode()
        status,body,_=self.send_request(method="GET",
            scope_overrides={"query_string":query})
        self.assertEqual(status,503)
        self.assertEqual(body,b"subscription_disabled")

    def test_24_opted_in_get_valid_only_no_body(self):
        app=self.make_app(get=True)
        query=urlencode({"hub.mode":"subscribe",
            "hub.verify_token":VERIFY,"hub.challenge":"00045"}).encode()
        status,body,_=self.send_request(
            app=app,method="GET",
            scope_overrides={"query_string":query},
            headers=[(b"host",HOST)],
            events=[{"type":"http.request","body":b"","more_body":False}])
        self.assertEqual((status,body),(200,b"00045"))

    def test_25_get_bad_token_not_echoed(self):
        app=self.make_app(get=True)
        status,body,_=self.send_request(
            app=app,method="GET",
            headers=[(b"host",HOST)],
            scope_overrides={"query_string":(
                b"hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=888")},
            events=[{"type":"http.request","body":b"","more_body":False}])
        self.assertEqual(status,403)
        self.assertNotIn(b"888",body)

    def test_26_get_with_body_denied_even_without_length(self):
        app=self.make_app(get=True)
        q=(b"hub.mode=subscribe&hub.verify_token="+VERIFY.encode()+
           b"&hub.challenge=12")
        result=self.send_request(app=app,method="GET",
            headers=[(b"host",HOST)],
            scope_overrides={"query_string":q},
            events=[{"type":"http.request","body":b"hidden",
                     "more_body":False}])
        self.assertEqual(result[0],400)

    def test_27_reject_oversized_header_names_and_control_chars(self):
        raw,sig=fixture()
        basic=[(b"host",HOST),(b"content-type",b"application/json"),
               (b"content-length",str(len(raw)).encode()),
               (b"x-hub-signature-256",sig.encode())]
        for headers in (
            basic+[(b"user-agent",b"X"*9000)],
            basic+[(b"x-nexus",b"hello\r\nworld")],
            basic+[(b"Host",HOST)],
            basic+[(b"x-nexus",b"\xff")],
            basic+[(b"x-nexus",b"x")]*49,
        ):
            with self.subTest(length=len(headers)):
                self.assertEqual(self.send_request(headers=headers)[0],400)

    def test_28_bad_scope_type_rejected(self):
        async def dummy(): return None
        async def send(_): return None
        with self.assertRaises(TypeError):
            asyncio.run(self.app({"type":"websocket"},dummy,send))

    def test_29_http_methods_do_not_trigger_side_effects(self):
        for method in ("PUT","PATCH","DELETE","HEAD","OPTIONS"):
            with self.subTest(method=method):
                self.assertEqual(self.send_request(method=method)[0],405)

    def test_30_no_socket_server_or_send_or_booking(self):
        for feature in ("listen","post","send_whatsapp",
                        "book","persist","ack_meta"):
            self.assertFalse(hasattr(self.app,feature))
        self.assertIn("no_provider_ack=True",repr(self.app))

    def test_31_wrong_get_framing_or_duplicate_host_denied(self):
        app=self.make_app(get=True)
        q=b"hub.mode=subscribe&hub.verify_token="+VERIFY.encode()+b"&hub.challenge=1"
        for headers in (
            [(b"host",HOST),(b"content-length",b"0")],
            [(b"host",HOST),(b"content-type",b"application/json")],
            [(b"host",HOST),(b"x-hub-signature-256",b"sha256="+b"0"*64)],
            [(b"host",HOST),(b"host",HOST)],
        ):
            with self.subTest(h=headers):
                status,_,_=self.send_request(
                    app=app,method="GET",headers=headers,
                    scope_overrides={"query_string":q},
                    events=[{"type":"http.request","body":b"",
                             "more_body":False}])
                self.assertEqual(status,400)

    def test_32_large_query_and_nonbytes_rejected(self):
        for q in (b"z"*4097,"not-bytes"):
            with self.subTest(query=type(q).__name__):
                self.assertEqual(self.send_request(
                    scope_overrides={"query_string":q})[0],400)

    def test_33_no_patient_or_secret_data_in_response(self):
        status,body,headers=self.send_request()
        self.assertEqual(status,503)
        for secret in (SECRET,VERIFY.encode(),PHONE.encode()):
            self.assertNotIn(secret,body)
            self.assertNotIn(secret,repr(self.app).encode())

    def test_34_malformed_header_envelope_rejected(self):
        for h in (None,{},[("host",HOST)],[(b"host",)],[(b"host",HOST,b"x")]):
            with self.subTest(headers=h):
                if h is None:
                    # None normally requests default valid headers in the helper;
                    # override the ASGI scope to test a missing raw header list.
                    status=self.send_request(scope_overrides={"headers":None})[0]
                else:
                    status=self.send_request(headers=h)[0]
                self.assertEqual(status,400)
