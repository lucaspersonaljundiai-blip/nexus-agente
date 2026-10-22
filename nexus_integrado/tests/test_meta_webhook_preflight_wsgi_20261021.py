"""WSGI wire-boundary tests: no server, no sockets, no secrets or patient data."""
from io import BytesIO
import unittest
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_preflight_wsgi import MetaWebhookPreflightWSGI
from test_meta_webhook_http_contract import fixture,SECRET,VERIFY,PHONE,PATH

HOST="callback.nexus-example.com"


class MetaWSGIPreflightTests(unittest.TestCase):
    def setUp(self):
        self.app=MetaWebhookPreflightWSGI(
            public_host=HOST,verify_token=VERIFY,
            app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE})

    def request(self,*,app=None,method="POST",body=None,signature=None,**changes):
        if body is None:
            body,auto=fixture()
        else:
            _,auto=fixture()
        if signature is None:
            signature=auto
        env={
            "REQUEST_METHOD":method,"PATH_INFO":PATH,
            "QUERY_STRING":"","HTTP_HOST":HOST,"SCRIPT_NAME":"",
            "wsgi.url_scheme":"https","nexus.trusted_tls_edge":True,
            "CONTENT_TYPE":"application/json",
            "CONTENT_LENGTH":str(len(body)),
            "HTTP_X_HUB_SIGNATURE_256":signature,
            "wsgi.input":BytesIO(body),
        }
        env.update(changes)
        result={}
        def start_response(status,headers):
            result["status"]=status
            result["headers"]=dict(headers)
        result["body"]=b"".join((app or self.app)(env,start_response))
        return result

    def test_01_signed_post_still_503_and_never_acks(self):
        response=self.request()
        self.assertTrue(response["status"].startswith("503 "))
        self.assertEqual(response["body"],b"inbound_not_ready")
        self.assertEqual(response["headers"]["Retry-After"],"60")

    def test_02_get_disabled_by_default(self):
        app=self.app
        challenge=urlencode({"hub.mode":"subscribe",
            "hub.verify_token":VERIFY,"hub.challenge":"042"})
        response=self.request(method="GET",CONTENT_LENGTH="",
            CONTENT_TYPE="",HTTP_X_HUB_SIGNATURE_256=None,
            **{"wsgi.input":None,"QUERY_STRING":challenge})
        self.assertTrue(response["status"].startswith("503 "))
        self.assertNotIn(b"042",response["body"])

    def test_03_opted_in_get_echoes_only_valid_challenge(self):
        app=MetaWebhookPreflightWSGI(public_host=HOST,verify_token=VERIFY,
            app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE},
            enable_test_get=True)
        challenge=urlencode({"hub.mode":"subscribe",
            "hub.verify_token":VERIFY,"hub.challenge":"0042"})
        response=self.request(app=app,method="GET",CONTENT_LENGTH="",
            CONTENT_TYPE="",HTTP_X_HUB_SIGNATURE_256=None,
            **{"wsgi.input":None,"QUERY_STRING":challenge})
        self.assertEqual(response["status"],"200 OK")
        self.assertEqual(response["body"],b"0042")

    def test_04_wrong_get_token_does_not_reflect_secret(self):
        app=MetaWebhookPreflightWSGI(public_host=HOST,verify_token=VERIFY,
            app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE},
            enable_test_get=True)
        result=self.request(app=app,method="GET",
            CONTENT_LENGTH="",CONTENT_TYPE="",
            HTTP_X_HUB_SIGNATURE_256=None,
            **{"wsgi.input":None,"QUERY_STRING":
                "hub.mode=subscribe&hub.verify_token=wrong-secret&hub.challenge=17"})
        self.assertTrue(result["status"].startswith("403"))
        self.assertNotIn(b"secret",result["body"])

    def test_05_unsigned_and_wrong_hmac_are_blocked(self):
        for sig in ("", "sha256="+"0"*64,"not-a-signature"):
            with self.subTest(sig=sig):
                self.assertTrue(self.request(
                    signature=sig)["status"].startswith("403"))

    def test_06_header_or_framing_tamper_cannot_be_acknowledged(self):
        raw,sig=fixture()
        with self.subTest(mode="tampered"):
            response=self.request(body=raw+b" ",signature=sig)
            self.assertTrue(response["status"].startswith("403"))

    def test_07_no_http_or_untrusted_edge_even_with_signed_data(self):
        for changes in (
            {"wsgi.url_scheme":"http"},
            {"nexus.trusted_tls_edge":False},
            {"nexus.trusted_tls_edge":"true"},
            {"nexus.trusted_tls_edge":1},
            {"nexus.trusted_tls_edge":None},
        ):
            with self.subTest(changes=changes):
                self.assertTrue(self.request(**changes)["status"].startswith("403"))

    def test_08_forbid_forwarding_claims_and_sensitive_headers(self):
        for header in ("HTTP_X_FORWARDED_PROTO","HTTP_FORWARDED",
                       "HTTP_X_FORWARDED_FOR","HTTP_X_FORWARDED_HOST",
                       "HTTP_X_REAL_IP","HTTP_TRANSFER_ENCODING",
                       "HTTP_AUTHORIZATION","HTTP_COOKIE",
                       "HTTP_EXPECT","HTTP_CONTENT_ENCODING","HTTP_ORIGIN"):
            with self.subTest(header=header):
                self.assertTrue(self.request(**{header:"ignored"})[
                    "status"].startswith("403"))

    def test_09_wrong_host_or_path_fails_before_body(self):
        for changes in ({"HTTP_HOST":"other.example.com"},
                        {"HTTP_HOST":HOST+":443"},
                        {"PATH_INFO":PATH+"/"},
                        {"PATH_INFO":"//integrations/meta/webhook"},
                        {"SCRIPT_NAME":"/prefix"}):
            with self.subTest(changes=changes):
                self.assertTrue(self.request(**changes)["status"].startswith("404"))

    def test_10_bad_content_types_rejected(self):
        for content in ("text/plain","application/json; charset=utf-8","",
                        "application/x-www-form-urlencoded"):
            with self.subTest(content=content):
                self.assertTrue(self.request(CONTENT_TYPE=content)[
                    "status"].startswith("415"))

    def test_11_query_on_post_rejected(self):
        self.assertTrue(self.request(
            QUERY_STRING="token=public")["status"].startswith("400"))

    def test_12_strict_body_size_and_content_length(self):
        for length,status in (("","411"),("0","411"),("01","411"),
                              ("-1","411"),("abc","411"),
                              ("9"*100,"411"),("65537","413")):
            with self.subTest(length=length):
                response=self.request(CONTENT_LENGTH=length)
                self.assertTrue(response["status"].startswith(status))

    def test_13_truncated_body_rejected(self):
        body,sig=fixture()
        response=self.request(body=body,signature=sig,
                              CONTENT_LENGTH=str(len(body)+2))
        self.assertTrue(response["status"].startswith("400"))

    def test_14_overlong_real_body_rejected(self):
        huge=b"a"*(64*1024+1)
        result=self.request(body=huge,signature="sha256="+"0"*64)
        self.assertTrue(result["status"].startswith("413"))

    def test_15_unknown_provider_phone_rejected(self):
        body,sig=fixture(phone="987654321098765")
        result=self.request(body=body,signature=sig)
        self.assertTrue(result["status"].startswith("403"))

    def test_16_non_post_methods_cannot_trigger_any_action(self):
        for method in ("PUT","PATCH","DELETE","HEAD","OPTIONS","TRACE"):
            with self.subTest(method=method):
                self.assertTrue(self.request(method=method)[
                    "status"].startswith("405"))

    def test_17_security_headers_always_set(self):
        response=self.request()
        self.assertEqual(response["headers"]["Cache-Control"],"no-store, private")
        self.assertEqual(response["headers"]["X-Content-Type-Options"],"nosniff")
        self.assertIn("default-src 'none'",
                      response["headers"]["Content-Security-Policy"])

    def test_18_wont_leak_any_secrets_in_repr_or_response(self):
        response=self.request()
        for secret in (VERIFY,SECRET.decode(),PHONE):
            self.assertNotIn(secret,repr(self.app))
            self.assertNotIn(secret,response["body"].decode())
        self.assertIn("preproduction_only",repr(self.app))

    def test_19_injected_read_failure_fails_closed(self):
        class BadInput:
            def read(self,n):
                raise OSError("mock internal disk secret")
        result=self.request(**{"wsgi.input":BadInput()})
        self.assertTrue(result["status"].startswith("400"))
        self.assertNotIn(b"secret",result["body"])

    def test_20_bad_constructor_options_fail(self):
        cases=(
            {"public_host":"localhost"},
            {"public_host":"localhost:80"},
            {"public_host":"127.0.0.1"},
            {"public_host":"evil.com:443"},
            {"public_host":"other.invalid"},
            {"verify_token":"short"},
            {"app_secret":b"short"},
            {"enable_test_get":"true"},
            {"clinic_phone_ids":{"a":PHONE,"b":PHONE}},
        )
        for patch in cases:
            args=dict(public_host=HOST,verify_token=VERIFY,app_secret=SECRET,
                      clinic_phone_ids={"clinic-a":PHONE})
            args.update(patch)
            with self.subTest(patch=list(patch)),self.assertRaises(ValueError):
                MetaWebhookPreflightWSGI(**args)

    def test_21_no_module_listener_or_send_capabilities(self):
        for forbidden in ("send","send_whatsapp","book","listen",
                          "subscribe","persist_inbound","ack_provider"):
            self.assertFalse(hasattr(self.app,forbidden))

    def test_22_duplicate_json_field_invalid_not_a_200(self):
        bad=b'{"object":"whatsapp_business_account","object":"x","entry":[]}'
        import hashlib,hmac
        signature="sha256="+hmac.new(SECRET,bad,hashlib.sha256).hexdigest()
        result=self.request(body=bad,signature=signature)
        self.assertTrue(result["status"].startswith("400"))

    def test_23_invalid_post_input_never_reaches_body_verifier(self):
        for value in (None,object()):
            with self.subTest(value=type(value).__name__):
                result=self.request(**{"wsgi.input":value})
                self.assertTrue(result["status"].startswith("400"))

    def test_24_bad_get_framing_fails_closed_even_opted_in(self):
        app=MetaWebhookPreflightWSGI(public_host=HOST,verify_token=VERIFY,
            app_secret=SECRET,clinic_phone_ids={"clinic-a":PHONE},
            enable_test_get=True)
        for bad in ({"CONTENT_LENGTH":"0"},
                    {"CONTENT_TYPE":"text/plain"},
                    {"HTTP_X_HUB_SIGNATURE_256":"sha256="+"a"*64}):
            with self.subTest(bad=bad):
                r=self.request(app=app,method="GET",**bad)
                self.assertTrue(r["status"].startswith("400"))
