import copy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest

from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v8_session_protocol import (
    action_token, build_message, inspect_incoming, sender_digest,
    validate_session_payload, verify_action,
)

UTC = timezone.utc
KEY = b"private-session-test-key-32-bytes!"
SECRET = b"private-meta-signature-test-key-32"
RECIPIENT = "5511999999999"
PHONE = "123456"
NOW = datetime(2026, 11, 19, 14, 3, tzinfo=UTC)
SENT = NOW - timedelta(minutes=2)

def iso(value):
    return value.isoformat().replace("+00:00", "Z")

def snapshot(phase="OFFERED"):
    start = datetime(2026, 11, 20, 10, tzinfo=UTC)
    return {
        "session_id": "solo-session-one", "clinic_id": "solo",
        "sender_digest": sender_digest(digest_key=KEY, clinic_id="solo", sender=RECIPIENT),
        "calendar_id": "private-test-calendar", "audio_enabled": False,
        "answers": {"motive": "avaliacao_ficticia", "visit": "primeira_consulta",
                    "exams": "sim", "exam_kind": "radiografia_ficticia"},
        "confirmed_at": iso(NOW - timedelta(hours=1)),
        "expires_at": iso(NOW + timedelta(hours=23)),
        "self_review_approved": True, "binding_hash": "a" * 64,
        "phase": phase, "generation": 2, "revision": 7,
        "state": {
            "options": [{"slot_id": "slot-" + str(i),
                         "start": iso(start + timedelta(minutes=30 * i)),
                         "end": iso(start + timedelta(minutes=30 * i + 20))} for i in range(3)],
            "offer_expires_at": iso(NOW + timedelta(minutes=5)),
            "selected_slot": "slot-0", "selection_event_digest": "1" * 64,
            "confirmation_event_digest": "2" * 64,
            "professional_event_digest": None,
            "professional_expires_at": iso(start - timedelta(minutes=5)), "booking": None,
        },
    }

def plan(kind="offer", session=None):
    phase = {"offer": "OFFERED", "patient_review": "SELECTED",
             "professional_review": "AWAITING_PROFESSIONAL",
             "patient_pending": "AWAITING_PROFESSIONAL", "renew": "NEEDS_REOFFER",
             "resume": "READY", "confirmed": "BOOKED", "status": "OFFERED"}[kind]
    return build_message(session or snapshot(phase), kind, KEY, RECIPIENT)

def booked_snapshot():
    session = snapshot("BOOKED")
    session["state"].update(professional_event_digest="3" * 64, booking={
        "status": "CONFIRMED", "run_id": "nia-v6-session-booking",
        "operation_ref": "operation-one", "event_id": "calendar-event-one",
        "verified_at": iso(NOW - timedelta(hours=2))})
    return session

def interactive_event(token, *, timestamp=NOW, context="wamid.prompt", provider_id="wamid.action"):
    event = {"id": provider_id, "from": RECIPIENT, "timestamp": str(int(timestamp.timestamp())),
             "type": "interactive", "interactive": {
                 "type": "button_reply", "button_reply": {"id": token, "title": "Untrusted title"}}}
    if context is not None:
        event["context"] = {"id": context}
    return event

def envelope(event, *, status=False, phone=PHONE):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{
        "field": "messages", "value": {"messaging_product": "whatsapp",
            "metadata": {"phone_number_id": phone}, "statuses" if status else "messages": [event]}}]}]}

def inspect(event, *, now=NOW, status=False, phone=PHONE, bad_signature=False, raw=None):
    raw = raw if raw is not None else json.dumps(envelope(event, status=status, phone=phone)).encode()
    signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    if bad_signature:
        signature = "sha256=" + "0" * 64
    return inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
                            clinic_id="solo", phone_id=PHONE, sender=RECIPIENT, now=now)

class SessionProtocolTests(unittest.TestCase):
    def verify(self, event, action, **changes):
        args = dict(digest_key=KEY, now=NOW, prompt_id="wamid.prompt", prompt_sent_at=SENT,
                    self_review_approved=False)
        args.update(changes)
        return verify_action(event, action, **args)

    def test_end_to_end_patient_choice_has_scoped_token_and_private_event_data(self):
        planned = plan()
        action = planned["actions"][0]
        parsed = inspect(interactive_event(action["token"]))
        verified = self.verify(parsed, action)
        self.assertEqual((verified["role"], verified["action"], verified["choice"]),
                         ("PATIENT", "SELECT", "slot-0"))
        self.assertEqual(parsed["provider_event_id"], "wamid.action")
        self.assertEqual(parsed["timestamp"].tzinfo, UTC)
        self.assertNotIn(RECIPIENT, str(parsed))
        self.assertEqual(parsed["event_digest"], inspect(interactive_event(action["token"]))["event_digest"])
        self.assertNotEqual(parsed["event_digest"], inspect(interactive_event(
            action["token"], provider_id="wamid.different"))["event_digest"])

    def test_hmac_binds_every_scope_and_normalizes_utc_expiry(self):
        original = plan()["actions"][0]
        values = {"session_id": "different-session", "clinic_id": "another-clinic",
                  "sender_digest": "b" * 64, "generation": 3, "message_key": "offer:2:8",
                  "action": "CONFIRM", "choice": "slot-1", "binding_hash": "c" * 64,
                  "request_hash": "d" * 64, "expires_at": iso(NOW + timedelta(minutes=4))}
        for field, value in values.items():
            with self.subTest(field=field):
                changed = {**original, field: value}
                self.assertNotEqual(original["token"], action_token(changed, digest_key=KEY))
        changed = {**original, "expires_at": datetime.fromisoformat(original["expires_at"].replace(
            "Z", "+00:00")).astimezone(timezone(timedelta(hours=-3)))}
        self.assertEqual(original["token"], action_token(changed, digest_key=KEY))
        self.assertTrue(original["token"].startswith("NXS8S."))
        self.assertNotIn("slot-0", original["token"])
        patient = plan("patient_review")["actions"][1]
        professional = {**patient, "role": "PROFESSIONAL_TEST"}
        self.assertNotEqual(action_token(patient, digest_key=KEY), action_token(professional, digest_key=KEY))

    def test_strict_action_types_and_role_action_combinations(self):
        original = plan()["actions"][0]
        for changes in ({"generation": True}, {"role": "PATIENT", "action": "APPROVE"},
                        {"role": "PROFESSIONAL_TEST", "action": "SELECT"},
                        {"choice": ""}, {"request_hash": "bad"}, {"expires_at": "2026-11-20"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                action_token({**original, **changes}, digest_key=KEY)

    def test_render_is_deterministic_does_not_mutate_or_consult_wallclock(self):
        session = snapshot()
        before = copy.deepcopy(session)
        self.assertEqual(plan(session=session), plan(session=session))
        self.assertEqual(session, before)
        for key in ("confirmed_at", "expires_at"):
            session[key] = session[key].replace("2026", "2006")
        for key in ("offer_expires_at", "professional_expires_at"):
            session["state"][key] = session["state"][key].replace("2026", "2006")
        for option in session["state"]["options"]:
            for key in ("start", "end"):
                option[key] = option[key].replace("2026", "2006")
        self.assertTrue(plan(session=session)["actions"])

    def test_bookkeeping_revision_last_user_and_booking_epoch_do_not_change_payload_or_tokens(self):
        cases = (("offer", "OFFERED"), ("patient_review", "SELECTED"),
                 ("professional_review", "AWAITING_PROFESSIONAL"),
                 ("patient_pending", "AWAITING_PROFESSIONAL"),
                 ("resume", "NEEDS_OFFER"), ("renew", "NEEDS_REOFFER"))
        for kind, phase in cases:
            session = snapshot(phase)
            original = plan(kind, session)
            session["revision"] += 40
            session["last_user_at"] = iso(NOW + timedelta(minutes=1))
            session["bookepoch"] = 9
            session["state"].update(last_user_at=iso(NOW), booking_epoch=8,
                                    bookepoch=9, harmless_delivery_count=3)
            with self.subTest(kind=kind):
                self.assertEqual(original, plan(kind, session))
                self.assertTrue(original["message_key"].startswith(kind + ":2:"))

    def test_effective_option_change_changes_message_key_and_all_offer_tokens(self):
        session = snapshot()
        original = plan(session=session)
        session["state"]["options"][1]["start"] = "2026-11-20T10:35:00Z"
        session["state"]["options"][1]["end"] = "2026-11-20T10:55:00Z"
        modified = plan(session=session)
        self.assertNotEqual(original["message_key"], modified["message_key"])
        self.assertTrue(all(a["token"] != b["token"] for a, b in zip(
            original["actions"], modified["actions"])))

    def test_status_requires_explicit_request_and_is_stable_across_bookkeeping(self):
        for phase in ("NEEDS_OFFER", "APPROVED", "HOLD", "OFFERED"):
            session = snapshot(phase)
            with self.subTest(phase=phase):
                with self.assertRaises(PermissionError):
                    plan("status", session)
                session["state"]["status_event_digest"] = "4" * 64
                original = plan("status", session)
                session["revision"] += 1
                session["state"]["last_user_at"] = iso(NOW)
                self.assertEqual(original, plan("status", session))
                session["state"]["status_event_digest"] = "5" * 64
                self.assertNotEqual(original["message_key"], plan("status", session)["message_key"])
                self.assertEqual(original["actions"], [])

    def test_nonconfirmation_notice_is_not_repeated_on_offer_or_patient_review(self):
        for kind in ("offer", "patient_review"):
            self.assertNotIn("ainda não está confirmada", plan(kind)["payload"]["interactive"]["body"]["text"])
            self.assertTrue(plan(kind)["payload"]["interactive"]["body"]["text"].startswith("Paciente — teste\n\n"))
        self.assertTrue(plan("resume")["payload"]["text"]["body"].startswith("Paciente — teste\n\n"))
        body = plan("professional_review")["payload"]["interactive"]["body"]["text"]
        self.assertIn("Profissional — teste", body)
        self.assertIn("Neste teste, aprova este horário?", body)
        self.assertNotIn("verificação da agenda", body)

    def test_closed_session_notifications_have_no_action_deadline_but_keep_original_binding(self):
        for phase in ("EXPIRED", "HOLD", "BOOKED"):
            session = booked_snapshot() if phase == "BOOKED" else snapshot(phase)
            session["confirmed_at"] = iso(NOW - timedelta(hours=25))
            session["expires_at"] = iso(NOW - timedelta(hours=1))
            session["state"]["status_event_digest"] = "4" * 64
            with self.subTest(phase=phase):
                result = plan("status", session)
                self.assertIsNone(result["expires_at"])
                self.assertEqual(result["actions"], [])
                self.assertEqual(result["payload"]["type"], "text")
                session["expires_at"] = iso(NOW - timedelta(hours=2))
                self.assertNotEqual(result["message_key"], plan("status", session)["message_key"])
        session = booked_snapshot()
        receipt = plan("confirmed", session)
        self.assertIsNone(receipt["expires_at"])
        self.assertEqual(receipt["actions"], [])
        for kind in ("offer", "patient_review", "professional_review", "renew"):
            self.assertIsNotNone(plan(kind)["expires_at"])
            self.assertTrue(all(action["expires_at"] is not None for action in plan(kind)["actions"]))

    def test_status_of_a_past_booking_says_it_already_happened_only_when_frozen_in_state(self):
        from scripts.v8_session_protocol import booked_start, past_marker
        session = booked_snapshot()
        session["state"]["status_event_digest"] = "4" * 64
        before = plan("status", session)["payload"]["text"]["body"]
        self.assertIn("Agendamento confirmado para", before)
        start = booked_start(session)
        session["state"]["booking_past_notice"] = past_marker(start + timedelta(hours=1))
        self.assertEqual(plan("status", session)["payload"]["text"]["body"], before)
        session["state"]["booking_past_notice"] = past_marker(start)
        after = plan("status", session)["payload"]["text"]["body"]
        self.assertIn("já foi realizada", after)
        self.assertNotIn("confirmado", after)
        self.assertEqual(plan("confirmed", session)["payload"]["text"]["body"], before)

    def test_access_blocked_status_is_honest_and_part_of_message_identity(self):
        for phase in ("NEEDS_OFFER", "APPROVED"):
            session = snapshot(phase)
            session["state"]["status_event_digest"] = "4" * 64
            base = plan("status", session)
            keys = []
            for access in ("ACCESS_RENEWAL_REQUIRED", "ACCESS_UNAVAILABLE"):
                session["state"]["access_status"] = access
                result = plan("status", session)
                self.assertEqual(result["payload"]["text"]["body"],
                    "Seu pedido está salvo. O acesso à agenda precisa ser restabelecido para continuar.")
                self.assertNotEqual(result["message_key"], base["message_key"])
                keys.append(result["message_key"])
            self.assertNotEqual(*keys)
            session["state"]["access_status"] = "TOKEN_WAIT"
            result = plan("status", session)
            self.assertEqual(result["payload"]["text"]["body"],
                             "Seu pedido está salvo. Aguarde um pouco para continuarmos.")
            self.assertNotIn("verificando", result["payload"]["text"]["body"])
            self.assertNotIn("Vou consultar", result["payload"]["text"]["body"])

    def test_booked_status_explains_pending_verification_without_erasing_receipt(self):
        session = booked_snapshot()
        session["state"]["status_event_digest"] = "4" * 64
        verified = copy.deepcopy(session["state"]["booking"])
        finished = plan("status", session)
        self.assertIn("Agendamento confirmado", finished["payload"]["text"]["body"])
        keys = []
        for reason in ("BOOKING_REQUIRES_REVIEW", "CALENDAR_EPOCH_REQUIRES_REVIEW"):
            session["state"]["reason"] = reason
            result = plan("status", session)
            self.assertIn("verificação pendente", result["payload"]["text"]["body"])
            self.assertNotIn("Agendamento confirmado", result["payload"]["text"]["body"])
            self.assertNotEqual(result["message_key"], finished["message_key"])
            self.assertEqual(session["state"]["booking"], verified)
            self.assertIsNone(result["expires_at"])
            keys.append(result["message_key"])
        self.assertNotEqual(*keys)

    def test_recipient_duration_mode_and_intake_are_exact(self):
        for changes in ({"sender_digest": "b" * 64}, {"audio_enabled": True},
                        {"generation": True}, {"revision": True},
                        {"expires_at": iso(NOW + timedelta(hours=24))},
                        {"confirmed_at": "2026-11-19T13:00:00"},
                        {"answers": {"motive": "free text"}}):
            session = snapshot()
            session.update(changes)
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                plan(session=session)
        with self.assertRaises(PermissionError):
            build_message(snapshot(), "offer", KEY, "5511888888888")

    def test_offer_buttons_are_three_chronological_brasilia_choices_without_debug_ids(self):
        planned = plan()
        interactive = planned["payload"]["interactive"]
        self.assertEqual(len(interactive["action"]["buttons"]), 3)
        self.assertIn("20/11/2026 às 07:00", interactive["body"]["text"])
        for button in interactive["action"]["buttons"]:
            self.assertLessEqual(len(button["reply"]["title"]), 20)
        text = interactive["body"]["text"]
        for private in ("solo-session-one", "slot-0", "private-test-calendar", RECIPIENT, "a" * 64):
            self.assertNotIn(private, text)
        for change in ("duplicate", "unsorted", "four", "already_started"):
            session = snapshot()
            rows = session["state"]["options"]
            if change == "duplicate":
                rows[1] = copy.deepcopy(rows[0])
            elif change == "unsorted":
                rows.reverse()
            elif change == "four":
                rows.append(copy.deepcopy(rows[-1]))
            else:
                session["state"]["offer_expires_at"] = rows[0]["start"]
            with self.subTest(change=change), self.assertRaises(PermissionError):
                plan(session=session)

    def test_professional_review_requires_explicit_true_opt_in_and_correct_phase(self):
        for flag in (False, None, "YES", 1):
            session = snapshot("AWAITING_PROFESSIONAL")
            session["self_review_approved"] = flag
            with self.subTest(flag=flag), self.assertRaises(PermissionError):
                plan("professional_review", session)
        with self.assertRaises(PermissionError):
            plan("professional_review", snapshot("SELECTED"))
        professional = plan("professional_review")
        self.assertTrue(professional["payload"]["interactive"]["body"]["text"].startswith("Profissional — teste"))
        self.assertEqual([a["role"] for a in professional["actions"]], ["PROFESSIONAL_TEST"] * 2)
        self.assertEqual([a["action"] for a in professional["actions"]], ["APPROVE", "CHANGE"])
        self.assertEqual(plan("patient_pending")["actions"], [])

    def test_professional_deadline_is_independent_from_old_offer_but_before_appointment(self):
        professional = plan("professional_review")
        action = professional["actions"][0]
        late = NOW + timedelta(hours=3)
        parsed = inspect(interactive_event(action["token"], timestamp=late), now=late)
        self.assertEqual(self.verify(parsed, action, now=late, self_review_approved=True)["action"], "APPROVE")
        self.assertGreater(action["expires_at"], plan()["expires_at"])
        session = snapshot("AWAITING_PROFESSIONAL")
        session["state"]["professional_expires_at"] = session["state"]["options"][0]["start"]
        with self.assertRaises(PermissionError):
            plan("professional_review", session)

    def test_request_hash_changes_with_selected_slot_exact_times_and_confirmation_event(self):
        original = plan("professional_review")
        for change in ("slot", "time", "confirmation"):
            session = snapshot("AWAITING_PROFESSIONAL")
            if change == "slot":
                session["state"]["selected_slot"] = "slot-1"
            elif change == "time":
                session["state"]["options"][0]["end"] = "2026-11-20T10:25:00Z"
            else:
                session["state"]["confirmation_event_digest"] = "9" * 64
            updated = plan("professional_review", session)
            self.assertEqual(original["actions"][0]["binding_hash"], updated["actions"][0]["binding_hash"])
            self.assertNotEqual(original["actions"][0]["request_hash"], updated["actions"][0]["request_hash"])
            self.assertNotEqual(original["actions"][0]["token"], updated["actions"][0]["token"])

    def test_final_text_requires_verified_booking_and_three_distinct_events(self):
        session = snapshot("BOOKED")
        for status in (None, "CLAIMED", "UNKNOWN", "REJECTED"):
            session["state"]["booking"] = {"status": status}
            with self.subTest(status=status), self.assertRaises(PermissionError):
                plan("confirmed", session)
        session["state"].update(professional_event_digest="3" * 64, booking={
            "status": "CONFIRMED", "run_id": "nia-v6-session-booking",
            "operation_ref": "operation-one", "event_id": "calendar-event-one", "verified_at": iso(NOW)})
        self.assertEqual(plan("confirmed", session)["payload"]["text"]["body"],
                         "Agendamento confirmado para 20/11/2026 às 07:00 (horário de Brasília).")
        for field in ("event_id", "verified_at"):
            modified = copy.deepcopy(session)
            modified["state"]["booking"][field] = None
            with self.subTest(field=field), self.assertRaises(PermissionError):
                plan("confirmed", modified)
        session["state"]["professional_event_digest"] = "2" * 64
        with self.assertRaises(PermissionError):
            plan("confirmed", session)

    def test_renew_does_not_confirm_and_resume_does_not_repeat_intake(self):
        renewed = plan("renew")
        self.assertEqual([(a["role"], a["action"]) for a in renewed["actions"]], [("PATIENT", "RENEW")])
        resumed = plan("resume")
        self.assertEqual(resumed["actions"], [])
        self.assertIn("preservadas", resumed["payload"]["text"]["body"])
        self.assertNotIn("Bem-vindo", resumed["payload"]["text"]["body"])
        with self.assertRaises(PermissionError):
            plan("renew", snapshot("AWAITING_PROFESSIONAL"))

    def test_signature_exact_sender_and_phone_are_required(self):
        event = interactive_event(plan()["actions"][0]["token"])
        with self.assertRaises(PermissionError):
            inspect(event, bad_signature=True)
        with self.assertRaises(PermissionError):
            inspect(event, phone="654321")
        event["from"] = "5511888888888"
        with self.assertRaises(PermissionError):
            inspect(event)

    def test_duplicate_json_multiple_messages_and_mixed_statuses_are_rejected(self):
        event = interactive_event(plan()["actions"][0]["token"])
        raw = json.dumps(envelope(event)).encode().replace(b'"from":', b'"from":"5511888888888","from":')
        with self.assertRaises(PermissionError):
            inspect(event, raw=raw)
        for mixed in (False, True):
            body = envelope(event)
            value = body["entry"][0]["changes"][0]["value"]
            if mixed:
                value["statuses"] = [{"id": "wamid.status"}]
            else:
                value["messages"].append(copy.deepcopy(event))
            with self.subTest(mixed=mixed), self.assertRaises(PermissionError):
                inspect(event, raw=json.dumps(body).encode())

    def test_actual_message_timestamp_controls_freshness_not_receiving_time(self):
        token = plan()["actions"][0]["token"]
        for stamp in (NOW - timedelta(hours=24), NOW + timedelta(seconds=31)):
            with self.subTest(stamp=stamp), self.assertRaises(PermissionError):
                inspect(interactive_event(token, timestamp=stamp))
        self.assertEqual(inspect(interactive_event(token, timestamp=NOW + timedelta(seconds=30)))["kind"], "ACTION")

    def test_plain_text_can_only_request_renewal_never_approve(self):
        base = {"id": "wamid.text", "from": RECIPIENT, "timestamp": str(int(NOW.timestamp())), "type": "text"}
        for word in ("oi", "continuar", "horarios", " Horários ", "OI"):
            self.assertEqual(inspect({**base, "text": {"body": word}})["kind"], "RENEW")
        for word in ("Olá", "Bom dia!", "oi!"):
            self.assertEqual(inspect({**base, "text": {"body": word}})["kind"], "RENEW")
        for word in ("sim", "aprovar", "Confirmar", "1", "continuar e aprovar", "Teste", "qualquer coisa"):
            parsed = inspect({**base, "text": {"body": word}})
            # Free text is always answered (status reply) but can never approve
            # or select anything: no token, never an ACTION or RENEW.
            self.assertEqual(parsed["kind"], "QUERY")
            self.assertIsNone(parsed["token"])

    def test_explicit_queries_are_distinct_from_renewal_and_delivery_status(self):
        base = {"id": "wamid.query", "from": RECIPIENT,
                "timestamp": str(int(NOW.timestamp())), "type": "text"}
        expected = hmac.new(KEY, ("event\0solo\0wamid.query").encode(), hashlib.sha256).hexdigest()
        for text in ("status", "situação", "situacao", "meu horário", "meu horario",
                     "meus horários", "meus horarios", " STATUS "):
            with self.subTest(text=text):
                parsed = inspect({**base, "text": {"body": text}})
                self.assertEqual(parsed["kind"], "QUERY")
                self.assertIsNone(parsed["token"])
                self.assertEqual(parsed["event_digest"], expected)
                with self.assertRaises(PermissionError):
                    self.verify(parsed, plan("professional_review")["actions"][0], self_review_approved=True)
        query = {**base, "text": {"body": "status"}}
        with self.assertRaises(PermissionError):
            inspect(query, bad_signature=True)
        with self.assertRaises(PermissionError):
            inspect({**query, "from": "5511888888888"})
        for timestamp in (NOW-timedelta(hours=24), NOW+timedelta(seconds=31)):
            with self.subTest(timestamp=timestamp), self.assertRaises(PermissionError):
                inspect({**query, "timestamp": str(int(timestamp.timestamp()))})

    def test_legacy_message_vectors_remain_byte_identical(self):
        # Frozen from the pre-refinement module, including payload, actions,
        # tokens, key and deadline. No production identifiers or keys appear.
        vectors = (
            ("offer", "OFFERED", "a4c0c873e81d2c5263093aca4e0f66155c0312cf9c1ae99bacc7ba43497376d4"),
            ("patient_review", "SELECTED", "245759ec7f69f9eccdde35c7254ba670285792612c770fc7266c0b7a27cbe29a"),
            ("professional_review", "AWAITING_PROFESSIONAL", "563f95b9dbf7cf5f9c450d5ab305dc81d73be06e5130de39e6c962eb10269a3d"),
            ("renew", "NEEDS_REOFFER", "0b956672fdb9e2f705c89ccb7281ca479acd02c628b07114094c90634b093d59"),
            ("status", "NEEDS_REOFFER", "1ff3df98c4ae1d26f3acada60a4e44a45b7d07695db511967c25945f6f39b016"),
            ("status", "NEEDS_OFFER", "031171b1ba41845e2db636cf4de4eb4caaf201b46c4d514e05fcfc04c0e81fd4"),
            ("confirmed", "BOOKED", "2dc8e8fe2c62773bcc5f6e1df24986b6ba5d186661fb6274d9da1e54186df790"),
            ("status", "BOOKED", "1cc6115332db1919240ca8ac37f2172d82a94b84c0fa3c58692dcdb438740e7b"),
        )
        for kind, phase, expected in vectors:
            for reason in (None, "OFFER_EXPIRED", "REVIEW_EXPIRED", "SLOT_NO_LONGER_AVAILABLE"):
                session = booked_snapshot() if phase == "BOOKED" else snapshot(phase)
                if kind == "status":
                    session["state"]["status_event_digest"] = "4" * 64
                if reason is not None:
                    session["state"]["reason"] = reason
                raw = json.dumps(plan(kind, session), sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=True).encode("ascii")
                with self.subTest(kind=kind, phase=phase, reason=reason):
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), expected)

    def test_new_unavailable_notice_is_versioned_without_rewriting_legacy_renewals(self):
        session = snapshot("NEEDS_REOFFER")
        session["state"].update(reason="SLOT_NO_LONGER_AVAILABLE", status_event_digest="4" * 64)
        for kind in ("renew", "status"):
            legacy = plan(kind, session)
            changed = copy.deepcopy(session)
            changed["state"]["reason_message_version"] = 1
            updated = plan(kind, changed)
            text = (updated["payload"]["interactive"]["body"]["text"] if kind == "renew"
                    else updated["payload"]["text"]["body"])
            self.assertIn("O horário escolhido não está mais disponível", text)
            self.assertNotIn("prazo", text)
            self.assertNotEqual(legacy["message_key"], updated["message_key"])
            self.assertEqual(legacy["expires_at"], updated["expires_at"])
            if kind == "renew":
                self.assertNotEqual(legacy["actions"][0]["token"], updated["actions"][0]["token"])
                self.assertEqual(updated["actions"][0]["action"], "RENEW")
            for version in (None, True, "1"):
                changed["state"]["reason_message_version"] = version
                self.assertEqual(plan(kind, changed), legacy)
        for kind, phase in (("offer", "OFFERED"), ("patient_review", "SELECTED"),
                            ("professional_review", "AWAITING_PROFESSIONAL"), ("confirmed", "BOOKED")):
            protected = booked_snapshot() if phase == "BOOKED" else snapshot(phase)
            original = plan(kind, protected)
            protected["state"].update(reason="SLOT_NO_LONGER_AVAILABLE", reason_message_version=1,
                                      initial_query_only=True)
            self.assertEqual(plan(kind, protected), original)

    def test_initial_consultative_contact_does_not_promise_calendar_work(self):
        session = snapshot("NEEDS_OFFER")
        session["state"]["status_event_digest"] = "4" * 64
        legacy = plan("status", session)
        session["state"]["initial_query_only"] = True
        result = plan("status", session)
        self.assertEqual(result["payload"]["text"]["body"],
            "Suas respostas estão salvas. Envie continuar para consultar horários disponíveis.")
        self.assertEqual(result["actions"], [])
        self.assertNotEqual(result["message_key"], legacy["message_key"])
        session["state"]["access_status"] = "TOKEN_WAIT"
        self.assertEqual(plan("status", session), result)

    def test_legacy_foreign_and_malformed_tokens_are_ignored_without_authority(self):
        for token in ("NXS6." + "a" * 64, "NXS7." + "b" * 64, "NXS8S.bad", "APPROVE"):
            self.assertEqual(inspect(interactive_event(token))["kind"], "IGNORED")
        event = interactive_event(plan()["actions"][0]["token"])
        event["interactive"]["list_reply"] = {"id": event["interactive"]["button_reply"]["id"]}
        with self.assertRaises(PermissionError):
            inspect(event)

    def test_signed_status_is_only_status_and_has_its_own_event_identity(self):
        event = {"id": "wamid.prompt", "recipient_id": RECIPIENT,
                 "timestamp": str(int(NOW.timestamp())), "status": "delivered"}
        parsed = inspect(event, status=True)
        self.assertEqual((parsed["kind"], parsed["status"]), ("STATUS", "delivered"))
        self.assertIsNone(parsed["token"])
        with self.assertRaises(PermissionError):
            self.verify(parsed, plan()["actions"][0])
        event["status"] = "read"
        self.assertNotEqual(parsed["event_digest"], inspect(event, status=True)["event_digest"])
        event["recipient_id"] = "5511888888888"
        with self.assertRaises(PermissionError):
            inspect(event, status=True)

    def test_context_optional_but_if_present_requires_exact_accepted_receipt(self):
        action = plan()["actions"][0]
        self.verify(inspect(interactive_event(action["token"], context=None)), action)
        with self.assertRaises(PermissionError):
            self.verify(inspect(interactive_event(action["token"], context="wamid.old")), action)
        with self.assertRaises(PermissionError):
            self.verify(inspect(interactive_event(action["token"], context=None)), action, prompt_id=None)

    def test_verification_rejects_expiry_wrong_sender_tampering_and_pre_prompt_events(self):
        action = plan()["actions"][0]
        parsed = inspect(interactive_event(action["token"]))
        expiry = datetime.fromisoformat(action["expires_at"].replace("Z", "+00:00"))
        with self.assertRaises(PermissionError):
            self.verify(parsed, action, now=expiry)
        for changed in ({**parsed, "sender_digest": "f" * 64},
                        {**parsed, "token": "NXS8S." + "0" * 64},
                        {**parsed, "timestamp": SENT - timedelta(seconds=6)},
                        {**parsed, "timestamp": expiry}):
            with self.subTest(changed=changed["timestamp"]), self.assertRaises(PermissionError):
                self.verify(changed, action)
        for change in ({"generation": 3}, {"choice": "slot-1"}, {"request_hash": "f" * 64}):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                self.verify(parsed, {**action, **change})
        self.verify({**parsed, "timestamp": SENT - timedelta(seconds=5)}, action)

    def test_approval_needs_fresh_explicit_role_opt_in_even_for_same_patient_number(self):
        action = plan("professional_review")["actions"][0]
        parsed = inspect(interactive_event(action["token"]))
        for flag in (False, None, "YES", 1):
            with self.subTest(flag=flag), self.assertRaises(PermissionError):
                self.verify(parsed, action, self_review_approved=flag)
        approved = self.verify(parsed, action, self_review_approved=True)
        self.assertEqual((approved["role"], approved["action"]), ("PROFESSIONAL_TEST", "APPROVE"))
        patient = plan("patient_review")["actions"][0]
        with self.assertRaises(PermissionError):
            self.verify(inspect(interactive_event(patient["token"])), action, self_review_approved=True)

class _Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _):
        return b'{"messages":[{"id":"wamid.accepted"}]}'

class SessionTransportTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def opener(request, timeout):
            self.calls.append((request, timeout))
            return _Response()

        self.transport = V6MetaTestTransport(access_token="x" * 32, graph_version="v27.0",
            test_phone_number_id=PHONE, allowed_recipient=RECIPIENT, enabled=True, opener=opener)
        self.session = snapshot()
        self.payload = plan(session=self.session)["payload"]

    def send(self, payload=None, **kwargs):
        return self.transport.send_session_once(self.payload if payload is None else payload,
            session=kwargs.get("session", self.session), kind="offer", digest_key=KEY)

    def test_exact_session_payload_is_one_post_and_only_accepted_not_delivered(self):
        outcome = self.send()
        self.assertEqual((outcome.state, outcome.provider_id), ("ACCEPTED", "wamid.accepted"))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0][0].data), self.payload)
        self.assertEqual(self.calls[0][0].method, "POST")

    def test_canonical_reconstruction_rejects_recipient_body_token_and_extra_fields(self):
        for change in ("recipient", "body", "token", "extra", "snapshot"):
            payload, session = copy.deepcopy(self.payload), copy.deepcopy(self.session)
            if change == "recipient":
                payload["to"] = "5511888888888"
            elif change == "body":
                payload["interactive"]["body"]["text"] = "Agendamento confirmado."
            elif change == "token":
                payload["interactive"]["action"]["buttons"][0]["reply"]["id"] = "NXS7." + "a" * 64
            elif change == "extra":
                payload["unexpected"] = True
            else:
                session["generation"] += 1
            with self.subTest(change=change):
                self.assertEqual(self.send(payload, session=session).state, "UNKNOWN")
                self.assertEqual(self.calls, [])
                with self.assertRaises(PermissionError):
                    validate_session_payload(payload, session=session, kind="offer", digest_key=KEY, recipient=RECIPIENT)

    def test_disabled_transport_and_legacy_send_do_not_post_session_tokens(self):
        self.assertEqual(self.transport.send_once(self.payload).state, "UNKNOWN")
        self.transport._enabled = False
        self.assertEqual(self.send().state, "UNKNOWN")
        self.assertEqual(self.calls, [])

    def test_timeout_consumes_single_transport_attempt_without_retry(self):
        def timeout(request, timeout):
            self.calls.append(request)
            raise TimeoutError()
        self.transport._opener = timeout
        self.assertEqual(self.send().state, "UNKNOWN")
        self.assertEqual(len(self.calls), 1)

if __name__ == "__main__":
    unittest.main()
