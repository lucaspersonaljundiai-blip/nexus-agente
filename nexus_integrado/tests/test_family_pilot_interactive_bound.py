"""Offline UX/transport contract tests, NOT Meta/PG/concurrency acceptance."""
import copy
import hashlib
import hmac
import json
from datetime import timedelta
import unittest
from unittest.mock import Mock, patch
import urllib.error

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao import family_pilot_buttons as b
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from test_family_pilot_offer_snapshot import Cursor, NOW, KEY, TTL, SLOTS
from test_family_pilot_pg import offline_service_connection

PHONE = p.TEST_NUMBER
RECIPIENT = "5511000000000"  # fixture only, never transmitted


def envelope(identity="NXS1." + "a" * 64, *, kind="list_reply", title="Tuesday 10h", other=False):
    interaction = {"type": kind, kind: {"id": identity, "title": title}}
    if other:
        interaction["button_reply" if kind == "list_reply" else "list_reply"] = {"id": identity}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{
        "field": "messages", "value": {"messaging_product": "whatsapp",
        "metadata": {"phone_number_id": PHONE}, "messages": [{"id": "wamid.fixture001",
        "from": RECIPIENT, "type": "interactive", "interactive": interaction}]}}]}]}


def raw_event(**kw):
    return json.dumps(envelope(**kw), separators=(",", ":")).encode()


def make_offer():
    cur = Cursor()
    key = ("clinic", "contact")
    cur.sessions[key] = dict(stage="exams", motive="motive", visit_kind="first",
        exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None)
    plan = {}
    p._patient_turn(cur, *key, "2", offer_ttl_seconds=TTL, digest_key=KEY, reply_plan=plan)
    return cur, key, json.loads(cur.sessions[key]["offer_snapshot"]), plan


class AdditionalFlowTests(unittest.TestCase):
    def test_visible_notice_matches_persisted_payload_for_unavailable_expired_stale(self):
        for reason in ("unavailable", "expired", "stale"):
            cur, key, offer, plan = make_offer()
            slot = offer["options"][1][0]
            code = p._offer_code(offer, slot, "select", KEY)
            if reason == "unavailable": cur.bookings.add((key[0], slot))
            elif reason == "expired": cur.now += timedelta(seconds=TTL)
            else: code = "NXS1." + "f" * 64
            reply = p._patient_turn(cur, *key, code, input_kind="list_reply",
                offer_ttl_seconds=TTL, digest_key=KEY, reply_plan=plan)
            self.assertEqual(reply, plan["interactive"]["body"]["text"])
            self.assertIn("novamente", reply)
            self.assertFalse(cur.bookings - ({(key[0], slot)} if reason == "unavailable" else set()))

    def test_four_sessions_select_same_slot_sequential_interleaving_one_booking(self):
        # Deliberate interleaving with the SQL double, NOT concurrent PG proof.
        cur = Cursor(); codes = []
        for index in range(4):
            key = ("clinic", "contact" + str(index))
            cur.sessions[key] = dict(stage="exams", motive="motive", visit_kind="first",
                exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None)
            p._patient_turn(cur, *key, "2", offer_ttl_seconds=TTL, digest_key=KEY)
            offer = json.loads(cur.sessions[key]["offer_snapshot"])
            slot = offer["options"][1][0]
            p._patient_turn(cur, *key, p._offer_code(offer, slot, "select", KEY),
                input_kind="list_reply", offer_ttl_seconds=TTL, digest_key=KEY)
            codes.append((key, p._offer_code(offer, slot, "confirm", KEY)))
        for key, confirm in codes:
            p._patient_turn(cur, *key, confirm, input_kind="button_reply",
                offer_ttl_seconds=TTL, digest_key=KEY)
        self.assertEqual(len(cur.bookings), 1)
        self.assertEqual(sum(s["stage"] == "booked" for s in cur.sessions.values()), 1)
        self.assertEqual(sum(s["stage"] == "slots" for s in cur.sessions.values()), 3)

    def test_different_visible_reply_and_plan_rejected_before_transport(self):
        _, _, _, plan = make_offer()
        with self.assertRaisesRegex(ValueError, "disagree"):
            b.build_prepared_reply_payload(RECIPIENT, "Different", plan, interactive=True)


class ParserTests(unittest.TestCase):
    def test_signed_list_and_button_round_trip_preserves_id_and_type(self):
        for kind in ("list_reply", "button_reply"):
            raw = raw_event(kind=kind)
            sig = "sha256=" + hmac.new(KEY, raw, hashlib.sha256).hexdigest()
            inspected = inspect_signed_webhook(raw, sig, app_secret=KEY, clinic_phone_ids={"clinic": PHONE})
            self.assertTrue(inspected["signature_verified"])
            parsed = p._parse(raw, phone_id=PHONE)
            self.assertEqual(parsed["body"], "NXS1." + "a" * 64)
            self.assertEqual(parsed["input_kind"], kind)

    def test_signature_failure_cannot_reach_parser(self):
        raw = raw_event()
        with patch.object(p, "_parse") as parse:
            with self.assertRaises(PermissionError):
                inspect_signed_webhook(raw, "sha256=" + "0" * 64, app_secret=KEY, clinic_phone_ids={"clinic": PHONE})
            parse.assert_not_called()

    def test_title_is_never_choice_fallback(self):
        value = envelope()
        del value["entry"][0]["changes"][0]["value"]["messages"][0]["interactive"]["list_reply"]["id"]
        with self.assertRaises(ValueError):
            p._parse(json.dumps(value).encode(), phone_id=PHONE)

    def test_invite_button_ids_normalized_without_title_fallback(self):
        for identity in ("NEXUS_CONVITE_SIM", "NEXUS-INVITE-YES", "SIM, PARTICIPO"):
            result = p._parse(raw_event(identity=identity, kind="button_reply", title="ignored"), phone_id=PHONE)
            self.assertEqual(result["body"], "ACEITO")
            self.assertEqual(result["input_kind"], "button_reply")
        for identity in ("NEXUS_CONVITE_NAO", "NEXUS-INVITE-NO", "NÃO, OBRIGADO", "PARAR", "STOP"):
            self.assertEqual(p._parse(raw_event(identity=identity, kind="button_reply"), phone_id=PHONE)["body"], "PARAR")
        result = p._parse(raw_event(identity="unrelated", kind="button_reply", title="NEXUS_CONVITE_SIM"), phone_id=PHONE)
        self.assertEqual(result["body"], "unrelated")
        result = p._parse(raw_event(identity="NEXUS_CONVITE_SIM", kind="list_reply"), phone_id=PHONE)
        self.assertNotEqual(result["body"], "ACEITO")

    def test_mixed_and_unknown_reply_types_rejected(self):
        for kw in ({"other": True}, {"kind": "unknown"}):
            with self.assertRaises(ValueError):
                p._parse(raw_event(**kw), phone_id=PHONE)

    def test_duplicate_keys_rejected_in_signed_json(self):
        raw = raw_event().replace(b'"title":"Tuesday 10h"', b'"id":"other","title":"Tuesday 10h"')
        sig = "sha256=" + hmac.new(KEY, raw, hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            inspect_signed_webhook(raw, sig, app_secret=KEY, clinic_phone_ids={"clinic": PHONE})


class BoundUXTests(unittest.TestCase):
    def test_five_rows_legible_hidden_ids_only(self):
        cur, key, offer, plan = make_offer()
        self.assertEqual(plan["interactive"]["type"], "list")
        rows = plan["interactive"]["action"]["sections"][0]["rows"]
        self.assertEqual(len(rows), 5)
        self.assertTrue(all("NXS1." not in row["title"] for row in rows))
        self.assertTrue(all("fictício" not in row["title"] for row in rows))
        self.assertTrue(all(row["id"].startswith("NXS1.") for row in rows))
        self.assertNotIn(offer["id"], json.dumps(plan))

    def test_two_decisions_and_bound_back(self):
        cur, key, offer, plan = make_offer()
        slot = offer["options"][1][0]
        select = p._offer_code(offer, slot, "select", KEY)
        response = p._patient_turn(cur, *key, select, input_kind="list_reply",
            offer_ttl_seconds=TTL, digest_key=KEY, reply_plan=plan)
        self.assertFalse(cur.bookings)
        buttons = plan["interactive"]["action"]["buttons"]
        self.assertEqual([x["reply"]["title"] for x in buttons], ["Confirmar", "Voltar"])
        self.assertNotIn("NXS1.", response)
        confirm, back = (x["reply"]["id"] for x in buttons)
        p._patient_turn(cur, *key, back, input_kind="button_reply",
            offer_ttl_seconds=TTL, digest_key=KEY, reply_plan=plan)
        self.assertEqual(cur.sessions[key]["stage"], "slots")
        p._patient_turn(cur, *key, confirm, input_kind="button_reply",
            offer_ttl_seconds=TTL, digest_key=KEY, reply_plan=plan)
        self.assertFalse(cur.bookings)

    def test_text_containing_valid_hidden_id_cannot_select_or_confirm(self):
        cur, key, offer, plan = make_offer()
        slot = offer["options"][0][0]
        code = p._offer_code(offer, slot, "select", KEY)
        p._patient_turn(cur, *key, code, input_kind="text", offer_ttl_seconds=TTL, digest_key=KEY)
        self.assertEqual(cur.sessions[key]["stage"], "slots")
        p._patient_turn(cur, *key, code, input_kind="list_reply", offer_ttl_seconds=TTL, digest_key=KEY)
        confirm = p._offer_code(offer, slot, "confirm", KEY)
        for kind in ("text", "list_reply", "button"):
            p._patient_turn(cur, *key, confirm, input_kind=kind, offer_ttl_seconds=TTL, digest_key=KEY)
        self.assertFalse(cur.bookings)

    def test_hmac_action_clinic_contact_generation_expiry_and_slot_binding(self):
        _, _, offer, _ = make_offer()
        slot = offer["options"][0][0]
        code = p._offer_code(offer, slot, "select", KEY)
        for field in ("clinic", "contact", "id", "expires"):
            changed = {**offer, field: offer[field] + "x"}
            self.assertNotEqual(code, p._offer_code(changed, slot, "select", KEY))
        self.assertNotEqual(code, p._offer_code(offer, slot, "confirm", KEY))
        self.assertNotEqual(code, p._offer_code(offer, "other", "select", KEY))

    def test_missing_invalid_ttl_and_key_fail_closed(self):
        for ttl in (None, True, 0, -1, "120", p._MAX_OFFER_TTL_SECONDS + 1):
            with self.assertRaises(ValueError):
                p._validate_offer_configuration(ttl, KEY)
        with self.assertRaises(ValueError):
            p._validate_offer_configuration(TTL, b"short")
        cur, key, offer, _ = make_offer()
        with self.assertRaises(ValueError):
            p._patient_turn(cur, *key, "2", digest_key=KEY)
        self.assertFalse(cur.bookings)

    def test_configured_ttl_persisted_no_implicit_180(self):
        cur, key, offer, _ = make_offer()
        self.assertEqual(offer["ttl_seconds"], TTL)
        cur.now = NOW + timedelta(seconds=TTL)
        self.assertIsNone(p._read_offer(cur.sessions[key], *key, cur.now))

    def test_payload_validation_and_disabled_no_text_fallback(self):
        _, _, _, plan = make_offer()
        with self.assertRaises(PermissionError):
            b.build_prepared_reply_payload(RECIPIENT, "Readable", plan, interactive=False)
        for bad in ({}, {**plan, "to": "other"}, {"type": "text", "text": "hidden"}):
            with self.assertRaises(ValueError):
                b.build_prepared_reply_payload(RECIPIENT, "Readable", bad, interactive=True)
        for old in ("Copy " + "A" * 32 + "-2", '{"hidden":"data"}', "NXS1." + "a" * 64):
            with self.assertRaises(ValueError):
                b.build_prepared_reply_payload(RECIPIENT, old, interactive=False)

    def test_duplicate_or_visible_ids_rejected(self):
        _, _, _, plan = make_offer()
        rows = plan["interactive"]["action"]["sections"][0]["rows"]
        rows[1]["id"] = rows[0]["id"]
        with self.assertRaises(ValueError): b.validate_slot_payload(plan)
        _, _, _, plan = make_offer()
        plan["interactive"]["body"]["text"] = "NXS1." + "a" * 64
        with self.assertRaises(ValueError): b.validate_slot_payload(plan)


class SenderTests(unittest.TestCase):
    def fixture(self, payload, *, enabled=True):
        cur = Mock()
        cur.fetchone.return_value = (payload["interactive"]["body"]["text"] if payload else "Readable", "queued", payload)
        reply_row = cur.fetchone.return_value
        def execute(sql, args=()):
            cur.fetchone.return_value = (True,) if "has_column_privilege" in sql else reply_row
        cur.execute.side_effect = execute
        cur.rowcount = 1
        cur.__enter__ = Mock(return_value=cur)
        cur.__exit__ = Mock(return_value=False)
        commits = []
        conn = Mock()
        conn.cursor.return_value = cur
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(side_effect=lambda typ, *args: commits.append(typ is None))
        connect = Mock(return_value=conn)
        env = {"NEXUS_META_FAMILY_PILOT_ENABLED": "1", "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
               "NEXUS_META_FAMILY_SEND_APPROVED": "1", "NEXUS_FAMILY_SEND_ALLOWED_ROLE": "PAI",
               "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE, "NEXUS_META_EVENT_DIGEST_KEY": KEY.decode(),
               "NEXUS_META_ACCESS_TOKEN": "fixture-token-not-valid-anywhere-123456789", "NEXUS_META_GRAPH_VERSION": "v99.0",
               "NEXUS_META_POSTGRES_DSN": "postgresql://offline.invalid/fixture",
               "NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED": "1" if enabled else "0"}
        return cur, connect, env, commits

    def test_disabled_and_malformed_payload_do_not_consume_claim_or_send(self):
        _, _, _, plan = make_offer()
        for payload, enabled, exc in ((plan, False, PermissionError), ({}, True, ValueError)):
            cur, connect, env, commits = self.fixture(payload, enabled=enabled)
            with offline_service_connection(connect), \
                    patch("nexus_adaptacao.family_pilot_receipts.install_schema"), \
                    patch.object(sender.urllib.request, "build_opener") as network:
                with self.assertRaises(exc):
                    sender.send_prepared_reply_once(env, clinic_id="nexus-piloto", sender=RECIPIENT, event_digest="0" * 64)
                network.assert_not_called()
            self.assertFalse(any("SET delivery_state='attempted'" in str(c) for c in cur.execute.call_args_list))
            self.assertEqual(commits, [False])

    def test_valid_payload_claim_commits_before_one_attempt_unknown_never_retries(self):
        _, _, _, plan = make_offer()
        cur, connect, env, commits = self.fixture(plan)
        requests = []
        def attempt(req, **kw):
            self.assertEqual(commits, [True])
            requests.append(json.loads(req.data))
            raise urllib.error.URLError("synthetic unknown, no real network")
        transport = Mock()
        transport.open.side_effect = attempt
        with offline_service_connection(connect), \
                patch("nexus_adaptacao.family_pilot_receipts.install_schema"), \
                patch.object(sender.urllib.request, "build_opener", return_value=transport):
            result = sender.send_prepared_reply_once(env, clinic_id="nexus-piloto", sender=RECIPIENT, event_digest="0" * 64)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["interactive"], plan["interactive"])
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["meta_accepted"])
        self.assertEqual(result["external_attempts"], 1)


class IngestionTests(unittest.TestCase):
    def test_stop_button_revokes_consent_without_patient_turn_or_queued_reply(self):
        cur = Mock(); cur.fetchone.side_effect = [("PAI", True), None]
        cur.__enter__ = Mock(return_value=cur); cur.__exit__ = Mock(return_value=False)
        conn = Mock(); conn.cursor.return_value = cur
        conn.__enter__ = Mock(return_value=conn); conn.__exit__ = Mock(return_value=False)
        with offline_service_connection(Mock(return_value=conn)), \
                patch("nexus_adaptacao.family_pilot_receipts.install_schema"), \
                patch("nexus_adaptacao.family_pilot_window.bootstrap"), patch.object(p, "_patient_turn") as turn:
            result = p.ingest_pilot_message(raw_event(identity="STOP", kind="button_reply"),
                clinic_id="clinic", digest_key=KEY, test_phone_number_id=PHONE,
                dsn="postgresql://offline.invalid/fixture")
            turn.assert_not_called()
        self.assertTrue(any("SET consent_confirmed=FALSE" in c.args[0] for c in cur.execute.call_args_list))
        self.assertIsNone(result["reply"])
        event_call = next(c for c in cur.execute.call_args_list if "INSERT INTO nexus_family_pilot_events" in c.args[0])
        self.assertEqual(event_call.args[1][-1], "none")

    def test_plan_persists_in_same_event_and_input_type_ttl_forwarded(self):
        _, _, _, plan = make_offer()
        cur = Mock()
        cur.fetchone.side_effect = [("PAI", True), None]
        cur.__enter__ = Mock(return_value=cur); cur.__exit__ = Mock(return_value=False)
        conn = Mock(); conn.cursor.return_value = cur
        conn.__enter__ = Mock(return_value=conn); conn.__exit__ = Mock(return_value=False)
        def turn(*args, **kw):
            self.assertEqual(kw["input_kind"], "list_reply")
            self.assertEqual(kw["offer_ttl_seconds"], TTL)
            kw["reply_plan"].update(plan)
            return plan["interactive"]["body"]["text"]
        with offline_service_connection(Mock(return_value=conn)), \
                patch("nexus_adaptacao.family_pilot_receipts.install_schema"), \
                patch("nexus_adaptacao.family_pilot_window.bootstrap"), patch.object(p, "_patient_turn", side_effect=turn):
            p.ingest_pilot_message(raw_event(), clinic_id="clinic", digest_key=KEY,
                test_phone_number_id=PHONE, dsn="postgresql://offline.invalid/fixture", offer_ttl_seconds=TTL)
        event_call = next(x for x in cur.execute.call_args_list if "INSERT INTO nexus_family_pilot_events" in x.args[0])
        self.assertIn("reply_payload", event_call.args[0])
        self.assertEqual(json.loads(event_call.args[1][4]), plan)
        self.assertNotIn("NXS1.", event_call.args[1][3])



class BrasiliaSlotLabelTests(unittest.TestCase):
    def test_utc_and_z_labels_convert_to_brasilia(self):
        self.assertEqual(b.format_slot_label("2026-11-15T11:30:00+00:00"), "15/11 às 08:30")
        self.assertEqual(b.format_slot_label("2026-11-15T11:30Z"), "15/11 às 08:30")
    def test_previous_day_and_seconds_are_preserved(self):
        self.assertEqual(b.format_slot_label("2026-11-15T01:30:05+00:00"), "14/11 às 22:30:05")
    def test_legacy_label_is_preserved_and_naive_iso_is_refused(self):
        self.assertEqual(b.format_slot_label("Tuesday 10h"), "Tuesday 10h")
        with self.assertRaises(ValueError):
            b.format_slot_label("2026-11-15T11:30:00")

if __name__ == "__main__": unittest.main()
