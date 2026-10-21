"""Adversarial signed mock cost reconciliation; no provider or patient involved."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.cost_receipt_sandbox import (
    OfflineCostReceiptGateway, mock_message_id_for_intent,
)
from nexus_adaptacao.message_cost_ledger import MessageCostLedger


NOW = datetime(2026, 10, 21, 11, 30, tzinfo=timezone(timedelta(hours=-3)))
KEY_A = b"fictional-a-" + b"x"*48
KEY_B = b"fictional-b-" + b"y"*48


def op(i=1):
    return "op-" + format(i, "032x")


def fixture(*, key=KEY_A, clinic_id="clinicA", operation_id=None,
            message_id=None, status="accepted", actual_brl=None,
            occurred_at=None, **extra):
    linked_op = operation_id if operation_id is not None else op(1)
    body = {
        "kind": "nexus.mock.transport_cost.v1",
        "clinic_id": clinic_id,
        "operation_id": linked_op,
        "message_id": message_id if message_id is not None else
                      mock_message_id_for_intent(
                          fixture_signing_key=key, clinic_id=clinic_id,
                          operation_id=linked_op),
        "status": status,
        "actual_brl": actual_brl if actual_brl is not None else
                      ("0.030000" if status == "accepted" else "0.000000"),
        "occurred_at": occurred_at if occurred_at is not None else NOW.isoformat(),
    }
    body.update(extra)
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                     separators=(",",":")).encode("utf-8")
    signature = "sha256=" + hmac.new(key, raw, hashlib.sha256).hexdigest()
    return raw, signature


class SignedCostSandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = MessageCostLedger(Path(self.tmp.name)/"internal_cost.db")
        self.gateway = OfflineCostReceiptGateway(
            self.ledger, clinic_id="clinicA", fixture_signing_key=KEY_A)
        self.ledger.reserve(
            clinic_id="clinicA", month="2026-10", intent_id=op(1),
            estimated_brl="0.050000", monthly_cap_brl="0.100000")

    def ingest(self, *, overrides=None, raw=None, signature=None,
               now=NOW, gateway=None):
        if raw is None:
            raw, signed = fixture(**(overrides or {}))
            if signature is None:
                signature = signed
        return (gateway or self.gateway).ingest(raw=raw,signature=signature,now=now)

    def month(self, clinic="clinicA"):
        return self.ledger.month_summary(clinic_id=clinic,month="2026-10")

    def test_signed_accepted_settles_only_internal_cost(self):
        out = self.ingest()
        self.assertEqual(out["ledger_state"],"settled")
        self.assertTrue(out["mock_signature_verified"])
        self.assertFalse(out["real_provider_authenticated"])
        self.assertFalse(out["production_authorized"])
        self.assertEqual(out["messages_sent_here"],0)
        self.assertEqual(out["patients_billed_here"],0)
        self.assertEqual(self.month()["used_brl"],"0.030000")

    def test_receipt_with_zero_actual_cost(self):
        out=self.ingest(overrides={"actual_brl":"0.000000"})
        self.assertEqual(out["ledger_state"],"settled")
        self.assertEqual(self.month()["used_brl"],"0.000000")

    def test_receipt_over_budget_is_not_concealed(self):
        out=self.ingest(overrides={"actual_brl":"0.400000"})
        self.assertTrue(out["internal_cost_over_monthly_cap"])
        self.assertTrue(out["human_review_required"])
        self.assertEqual(self.month()["used_brl"],"0.400000")
        self.assertTrue(self.month()["over_cap"])

    def test_failed_before_send_releases_unambiguous_reservation(self):
        out=self.ingest(overrides={"status":"failed_before_send"})
        self.assertEqual(out["ledger_state"],"released")
        self.assertEqual(self.month()["remaining_brl"],"0.100000")
        self.assertEqual(self.month()["released"],1)

    def test_unknown_holds_cost_and_requires_review(self):
        out=self.ingest(overrides={"status":"unknown"})
        self.assertEqual(out["ledger_state"],"review_required")
        self.assertTrue(out["human_review_required"])
        self.assertEqual(self.month()["remaining_brl"],"0.050000")

    def test_unknown_then_late_signed_accepted_reconciles(self):
        self.ingest(overrides={"status":"unknown"})
        out=self.ingest(overrides={"status":"accepted","actual_brl":"0.040000"})
        self.assertEqual(out["ledger_state"],"settled")
        self.assertEqual(self.month()["pending_review"],0)
        self.assertEqual(self.month()["used_brl"],"0.040000")

    def test_unknown_then_failed_result_cannot_release_in_doubt_cost(self):
        self.ingest(overrides={"status":"unknown"})
        with self.assertRaises(ValueError):
            self.ingest(overrides={"status":"failed_before_send"})
        self.assertEqual(self.month()["pending_review"],1)

    def test_replayed_accepted_receipt_is_idempotent(self):
        self.ingest()
        out=self.ingest()
        self.assertTrue(out["idempotent"])
        self.assertEqual(self.month()["settled"],1)
        self.assertEqual(self.month()["used_brl"],"0.030000")

    def test_replayed_failure_is_idempotent(self):
        self.ingest(overrides={"status":"failed_before_send"})
        out=self.ingest(overrides={"status":"failed_before_send"})
        self.assertTrue(out["idempotent"])
        self.assertEqual(self.month()["released"],1)

    def test_different_amount_for_settled_intent_rejected(self):
        self.ingest()
        with self.assertRaises(ValueError):
            self.ingest(overrides={"actual_brl":"0.020000"})
        self.assertEqual(self.month()["used_brl"],"0.030000")

    def test_accepted_after_proven_unsent_is_rejected(self):
        self.ingest(overrides={"status":"failed_before_send"})
        with self.assertRaises(ValueError):
            self.ingest(overrides={"status":"accepted"})
        self.assertEqual(self.month()["released"],1)

    def test_unsigned_payload_rejected_before_db_mutation(self):
        raw,_=fixture()
        with self.assertRaises(PermissionError):
            self.ingest(raw=raw,signature=None)
        self.assertEqual(self.month()["reserved"],1)

    def test_tampered_body_rejected(self):
        raw,sign=fixture()
        changed=raw.replace(b"0.030000",b"0.900000")
        with self.assertRaises(PermissionError):
            self.ingest(raw=changed,signature=sign)
        self.assertEqual(self.month()["reserved"],1)

    def test_wrong_signing_key_rejected(self):
        raw,sig=fixture(key=KEY_B)
        with self.assertRaises(PermissionError):
            self.ingest(raw=raw,signature=sig)

    def test_bad_signature_format_rejected(self):
        raw,sig=fixture()
        for malformed in (sig.upper(),"garbage","sha256=00",sig+"x",123):
            with self.subTest(malformed=malformed),self.assertRaises(PermissionError):
                self.ingest(raw=raw,signature=malformed)

    def test_cross_clinic_signed_receipt_rejected(self):
        raw,sig=fixture(clinic_id="clinicB")
        with self.assertRaises(PermissionError):
            self.ingest(raw=raw,signature=sig)

    def test_cross_tenant_gateway_cannot_use_other_clinic_reservation(self):
        b=OfflineCostReceiptGateway(self.ledger,clinic_id="clinicB",
                                    fixture_signing_key=KEY_B)
        raw,sig=fixture(key=KEY_B,clinic_id="clinicB")
        with self.assertRaises(LookupError):
            self.ingest(raw=raw,signature=sig,gateway=b)

    def test_valid_signature_but_unlinked_mock_message_is_rejected(self):
        raw, signature = fixture(message_id="mock-msg-"+"b"*32)
        with self.assertRaises(PermissionError):
            self.ingest(raw=raw,signature=signature)
        self.assertEqual(self.month()["reserved"],1)
        self.assertEqual(self.month()["settled"],0)

    def test_other_valid_operation_message_cannot_reconcile_intent(self):
        other_message=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id=op(2))
        with self.assertRaises(PermissionError):
            self.ingest(overrides={"message_id":other_message})
        self.assertEqual(self.month()["used_brl"],"0.050000")

    def test_same_signed_mock_message_cannot_apply_to_second_cost_intent(self):
        self.ledger.reserve(
            clinic_id="clinicA",month="2026-10",intent_id=op(2),
            estimated_brl="0.040000",monthly_cap_brl="0.100000")
        msg_for_one=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id=op(1))
        with self.assertRaises(PermissionError):
            self.ingest(overrides={"operation_id":op(2),
                                   "message_id":msg_for_one})
        self.assertEqual(self.month()["settled"],0)
        self.assertEqual(self.month()["reserved"],2)

    def test_each_operation_gets_distinct_mock_message(self):
        one=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id=op(1))
        two=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id=op(2))
        self.assertNotEqual(one,two)
        self.assertTrue(one.startswith("mock-msg-"))
        self.assertEqual(len(one),41)
        self.assertEqual(self.ingest()["ledger_state"],"settled")

    def test_same_operation_in_other_clinic_gets_distinct_mock_message(self):
        one=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id=op(1))
        other=mock_message_id_for_intent(
            fixture_signing_key=KEY_A,clinic_id="clinicB",operation_id=op(1))
        self.assertNotEqual(one,other)

    def test_invalid_message_binding_inputs_fail_closed(self):
        for kw in (
            dict(fixture_signing_key=b"weak",clinic_id="clinicA",operation_id=op(1)),
            dict(fixture_signing_key=KEY_A,clinic_id="other tenant",operation_id=op(1)),
            dict(fixture_signing_key=KEY_A,clinic_id="clinicA",operation_id="patient-1"),
        ):
            with self.subTest(kwargs=kw),self.assertRaises(ValueError):
                mock_message_id_for_intent(**kw)

    def test_real_meta_message_id_not_accepted(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"message_id":"wamid.HBgNMTU1NTEyMzQ1NjcVAg"})

    def test_sensitive_patient_and_contact_fields_rejected(self):
        for field in ({"patient_name":"fictional person"},
                      {"phone":"+5511988887777"},
                      {"clinical_reason":"fictional data"},
                      {"text":"sensitive"}):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.ingest(overrides=field)
        self.assertEqual(self.month()["reserved"],1)

    def test_missing_field_rejected(self):
        raw, _=fixture()
        record=json.loads(raw)
        del record["operation_id"]
        new=json.dumps(record).encode()
        signature="sha256="+hmac.new(KEY_A,new,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.ingest(raw=new,signature=signature)

    def test_duplicate_json_keys_rejected_even_when_signed(self):
        raw=b'{"kind":"nexus.mock.transport_cost.v1","clinic_id":"clinicA","clinic_id":"clinicB"}'
        signature="sha256="+hmac.new(KEY_A,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.ingest(raw=raw,signature=signature)

    def test_wrong_envelope_kind_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"kind":"meta.real_receipt"})

    def test_unknown_status_rejected(self):
        for status in ("delivered","read","sent","billed",None):
            with self.subTest(status=status),self.assertRaises(ValueError):
                self.ingest(overrides={"status":status})

    def test_uncertain_and_failure_cannot_report_any_confirmed_amount(self):
        for status in ("unknown","failed_before_send"):
            with self.subTest(status=status),self.assertRaises(ValueError):
                self.ingest(overrides={"status":status,"actual_brl":"0.001000"})

    def test_cost_must_be_exact_decimal_string(self):
        for value in (True,0,None,"-1","1e2","NaN","0.0000001","10001.00"):
            # None is interpreted by fixture helper as default, so cover it in
            # a hand-built signed payload instead.
            with self.subTest(value=value):
                if value is None:
                    raw,_=fixture()
                    row=json.loads(raw)
                    row["actual_brl"]=None
                    raw=json.dumps(row).encode()
                    sig="sha256="+hmac.new(KEY_A,raw,hashlib.sha256).hexdigest()
                    with self.assertRaises(ValueError):
                        self.ingest(raw=raw,signature=sig)
                else:
                    with self.assertRaises(ValueError):
                        self.ingest(overrides={"actual_brl":value})

    def test_invalid_operation_id_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"operation_id":"patient:1234"})

    def test_missing_operation_cannot_settle_other_budget(self):
        with self.assertRaises(LookupError):
            self.ingest(overrides={"operation_id":op(2)})
        self.assertEqual(self.month()["reserved"],1)

    def test_expired_signed_fixture_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"occurred_at":(NOW-timedelta(hours=25)).isoformat()})

    def test_future_signed_fixture_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"occurred_at":(NOW+timedelta(minutes=1)).isoformat()})

    def test_offset_aware_utc_fixture_accepted(self):
        out=self.ingest(overrides={"occurred_at":NOW.astimezone(timezone.utc).isoformat()})
        self.assertEqual(out["ledger_state"],"settled")

    def test_naive_receipt_datetime_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(overrides={"occurred_at":"2026-10-21T11:30:00"})

    def test_naive_current_datetime_rejected(self):
        with self.assertRaises(ValueError):
            self.ingest(now=datetime(2026,10,21,11,30))

    def test_limit_payload_size(self):
        raw=b" "*2049
        sig="sha256="+hmac.new(KEY_A,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.ingest(raw=raw,signature=sig)

    def test_invalid_constructor_key(self):
        for bad in ("secret",b"short",None,True):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                OfflineCostReceiptGateway(self.ledger,clinic_id="clinicA",
                                          fixture_signing_key=bad)

    def test_invalid_constructor_clinic(self):
        with self.assertRaises(ValueError):
            OfflineCostReceiptGateway(self.ledger,clinic_id="bad clinic",
                                      fixture_signing_key=KEY_A)

    def test_parallel_replayed_receipts_count_only_once(self):
        raw,signature=fixture()
        with ThreadPoolExecutor(max_workers=10) as pool:
            outcome=list(pool.map(lambda _:self.gateway.ingest(
                raw=raw,signature=signature,now=NOW),range(20)))
        self.assertEqual(sum(x["idempotent"] is False for x in outcome),1)
        self.assertEqual(self.month()["settled"],1)
        self.assertEqual(self.month()["used_brl"],"0.030000")

    def test_static_no_network_or_payment_in_adapter(self):
        source=(Path(__file__).resolve().parents[1]/
                "nexus_adaptacao"/"cost_receipt_sandbox.py").read_text()
        for forbidden in ("requests.post(", "urlopen(", "send_message(", "invoice(",
                          "import google", "import meta"):
            self.assertNotIn(forbidden,source)


if __name__=="__main__":
    unittest.main()
