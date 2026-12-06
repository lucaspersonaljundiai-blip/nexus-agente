"""Durable-port integration with real signed intake and booking protocols.

These in-memory ports preserve receipts and journals across coordinator
instances. They model acknowledgement and ambiguity, never handset delivery.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import hashlib
import hmac
from types import SimpleNamespace
import unittest

from scripts.v8_intake_protocol import build_message, inspect_incoming, validate_state
from scripts.v8_intake_worker import FreshIntakeCoordinator, verify_intake_evidence
from scripts.v8_session_flow import instant
from scripts.v8_session_presentation import presentation_event_ref, resolve_presentation
from scripts.v8_session_protocol import (
    build_message as session_message, inspect_incoming as inspect_session_incoming,
)
from scripts.v8_session_store import _hash, initial_state as session_initial_state
from scripts.v8_session_worker import SessionCoordinator, SessionHalted
from tests.test_v8_intake_protocol import (
    KEY, SECRET, NOW, PATIENT, PHONE, image, iso, message, raw_envelope, reply, snapshot,
)
from tests.test_v8_session_worker import Store as ExistingSessionPort, Calendar


BINDING = dict(session_id="v8s-solo-fresh-20261120-a", clinic_id="solo",
    calendar_id="isolated-test-calendar", sender=PATIENT, phone_id=PHONE)


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class NormalStore(ExistingSessionPort):
    def __init__(self, clock):
        super().__init__(clock)
        self.view = None
        self.fresh = None
        self.old_booked = dict(session_id="v8s-old-booked", phase="BOOKED",
            answers={"motive": "revisao_ficticia"}, binding_hash="f"*64,
            state={"booking": {"event_id": "old-preserved-calendar-event"}})

    def snapshot(self, sid):
        if sid == self.old_booked["session_id"]:
            return deepcopy(self.old_booked)
        return deepcopy(self.view)

    @contextmanager
    def leader_lock(self, sid):
        assert not self.fresh.locked, "Promotion must release its lock before normal scheduling"
        yield self.allow_lock


class DurableIntakePort:
    def __init__(self, clock, normal):
        self.clock, self.normal = clock, normal
        normal.fresh = self
        self.view = snapshot("WAIT_USER")
        self.view["binding"] = {name: self.view[name] for name in ("clinic_id", "sender_digest",
            "calendar_id", "patient_sender", "professional_sender", "phone_id")}
        self.view["binding"].update(professional_id="test-professional", unit_id="test-unit")
        self.messages, self.inputs, self.events, self.processed = {}, [], [], set()
        self.claims, self.promotions = [], 0
        self.allow_lock, self.locked = True, False
        self.events.append(dict(event_ref="prepared:test", event_kind="PREPARED",
            from_revision=0, to_revision=0, inbox_event_digest=None, data={}, created_at=self.view["created_at"]))

    def snapshot(self, intake_id):
        assert intake_id == self.view["intake_id"]
        return deepcopy(self.view)

    @contextmanager
    def leadership(self, intake_id):
        if not self.allow_lock:
            yield False
            return
        assert not self.locked
        self.locked = True
        try:
            yield True
        finally:
            self.locked = False

    def pending_inputs(self, intake_id, *, limit=50):
        return deepcopy([r for r in self.inputs if r["event_digest"] not in self.processed][:limit])

    def list_messages(self, intake_id, *, with_presentation=False):
        result = deepcopy(list(self.messages.values()))
        if not with_presentation:
            for value in result:
                value.pop("presentation", None)
                value.pop("presentation_hmac", None)
        return result

    def commit_state(self, intake_id, *, expected_revision, state, event_ref,
                     event_kind, inbox_event_digest):
        if inbox_event_digest in self.processed:
            return dict(status="ALREADY_COMMITTED", intake=self.snapshot(intake_id))
        if expected_revision != self.view["revision"]:
            return dict(status="CONFLICT")
        validate_state(state)
        changed = state != self.view["state"]
        next_revision = expected_revision + int(changed)
        self.events.append(dict(event_ref=event_ref, event_kind=event_kind,
            from_revision=expected_revision, to_revision=next_revision, inbox_event_digest=inbox_event_digest,
            data=dict(from_stage=self.view["state"]["stage"], stage=state["stage"], state=deepcopy(state)),
            created_at=self.clock().isoformat()))
        self.view.update(state=deepcopy(state), revision=next_revision)
        self.processed.add(inbox_event_digest)
        return dict(status="COMMITTED", intake=self.snapshot(intake_id))

    def plan_message(self, intake_id, *, expected_revision, **plan):
        assert expected_revision == self.view["revision"]
        key = plan["message_key"]
        if key not in self.messages:
            self.messages[key] = dict(deepcopy(plan), intake_revision=expected_revision,
                stage=self.view["state"]["stage"], state="PLANNED", provider_id=None,
                created_at=self.clock().isoformat(), attempted_at=None, completed_at=None)
            self.events.append(dict(event_ref=presentation_event_ref(key), event_kind="MESSAGE_PRESENTATION",
                from_revision=expected_revision, to_revision=expected_revision, inbox_event_digest=None,
                data={k: deepcopy(plan[k]) for k in ("message_key", "presentation", "presentation_hmac")},
                created_at=self.clock().isoformat()))
        return dict(status="PLANNED", message=deepcopy(self.messages[key]))

    def claim_message_once(self, intake_id, key, *, expected_revision):
        assert expected_revision == self.view["revision"]
        assert self.messages[key]["state"] == "PLANNED"
        self.claims.append(key)
        self.messages[key].update(state="ATTEMPTED", attempted_at=self.clock().isoformat())
        return dict(status="CLAIMED", message=deepcopy(self.messages[key]))

    def finish_message_once(self, intake_id, key, *, outcome, provider_id):
        assert self.messages[key]["state"] == "ATTEMPTED"
        self.messages[key].update(state=outcome, provider_id=provider_id, completed_at=self.clock().isoformat())
        return dict(status="RECORDED", message=deepcopy(self.messages[key]))

    def evidence(self):
        return dict(inbox=deepcopy(self.inputs), events=deepcopy(self.events),
                    messages=self.list_messages(self.view["intake_id"], with_presentation=True))

    def promote_once(self, intake_id, *, verify):
        assert self.locked
        assert self.view["state"]["stage"] == "COMPLETE"
        if not verify(self.snapshot(intake_id), self.evidence()):
            return dict(status="DENIED")
        if self.normal.view is not None:
            return dict(status="ALREADY_PROMOTED", session=deepcopy(self.normal.view))
        confirmed = instant(self.view["state"]["confirmed_at"])
        immutable = dict(session_id=intake_id, binding=deepcopy(self.view["binding"]),
            answers=deepcopy(self.view["state"]["answers"]), audio_enabled=False,
            confirmed_at=confirmed.isoformat(), expires_at=(confirmed + timedelta(hours=24)).isoformat(),
            self_review_approved=True)
        state = session_initial_state()
        state["last_user_at"] = self.view["state"]["confirmed_at"]
        self.normal.view = {**immutable, **self.view["binding"], "binding_hash": _hash(immutable),
            "phase": "NEEDS_OFFER", "generation": 0, "revision": 0, "state": state,
            "origin_kind": "FRESH_INTAKE", "fresh_intake_id": intake_id}
        self.promotions += 1
        self.events.append(dict(event_ref="promoted:test", event_kind="PROMOTED",
            from_revision=self.view["revision"], to_revision=self.view["revision"],
            inbox_event_digest=None, data={}, created_at=self.clock().isoformat()))
        return dict(status="PROMOTED", session=deepcopy(self.normal.view))


class ImageAuthority:
    def __init__(self):
        self.descriptor, self.resolves, self.unavailable = image(), 0, False

    def resolve(self):
        self.resolves += 1
        if self.unavailable:
            raise PermissionError("Fresh original image unavailable")
        return deepcopy(self.descriptor)


class Transport:
    def __init__(self, fresh, normal):
        self.fresh, self.normal = fresh, normal
        self.intake_calls, self.normal_calls = [], []
        self.outcome, self.raise_after_attempt = "ACCEPTED", False

    def send_intake_once(self, payload, *, snapshot, digest_key, presentation):
        canonical = build_message(snapshot, digest_key=digest_key, recipient=PATIENT, presentation=presentation)
        recorded = self.fresh.messages[canonical["message_key"]]
        assert recorded["state"] == "ATTEMPTED"
        assert payload == canonical["payload"]
        assert resolve_presentation(recorded, session_id=snapshot["intake_id"], digest_key=digest_key) == presentation
        self.intake_calls.append(deepcopy(canonical))
        if self.raise_after_attempt:
            raise TimeoutError("Provider response never acknowledged")
        return SimpleNamespace(state=self.outcome,
            provider_id="wamid.intake." + str(len(self.intake_calls)) if self.outcome == "ACCEPTED" else None)

    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        canonical = session_message(session, kind, digest_key, PATIENT, presentation=presentation)
        assert self.normal.messages[canonical["message_key"]]["state"] == "ATTEMPTED"
        assert payload == canonical["payload"]
        assert not self.fresh.locked
        self.normal_calls.append((kind, deepcopy(canonical)))
        return SimpleNamespace(state="ACCEPTED", provider_id="wamid.session." + str(len(self.normal_calls)))


class FreshIntakeWorkerTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.normal = NormalStore(self.clock)
        self.store = DurableIntakePort(self.clock, self.normal)
        self.authority = ImageAuthority()
        self.transport = Transport(self.store, self.normal)
        self.calendar = Calendar(self.normal, self.clock)
        self.session = SessionCoordinator(store=self.normal, session_id=BINDING["session_id"], binding=BINDING,
            app_secret=SECRET, digest_key=KEY, transport=self.transport, calendar=self.calendar,
            clock=self.clock, image_authority=self.authority)
        self.worker = self.new_worker()

    def new_worker(self, *, v1_context=False):
        return FreshIntakeCoordinator(store=self.store, intake_id=BINDING["session_id"], binding=BINDING,
            app_secret=SECRET, digest_key=KEY, transport=self.transport, session_coordinator=self.session,
            image_authority=self.authority, clock=self.clock, v1_context=v1_context)

    def current_prompt(self):
        return deepcopy(list(self.store.messages.values())[-1])

    def add(self, *, text=None, choice=None, prompt=None, status=False, invalid=False, context=True):
        self.clock.advance(seconds=2)
        identifier = "wamid.input." + str(len(self.store.inputs))
        if status:
            value = dict(id=self.current_prompt()["provider_id"], recipient_id=PATIENT,
                timestamp=str(int(self.clock().timestamp())), status="delivered")
        elif text is not None:
            value = message(text, timestamp=self.clock(), provider_id=identifier)
        else:
            prompt = prompt or self.current_prompt()
            action = next(a for a in prompt["actions"] if a["choice"] == choice)
            value = reply(action["token"], timestamp=self.clock(), provider_id=identifier,
                          context=prompt["provider_id"] if context else None)
        raw = raw_envelope(value, status=status)
        signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
            clinic_id=BINDING["clinic_id"], phone_id=PHONE, sender=PATIENT, now=self.clock())
        row = dict(raw=raw, signature="sha256=" + "0"*64 if invalid else signature,
            event_digest=event["event_digest"], raw_sha256=hashlib.sha256(raw).hexdigest(),
            created_at=self.clock().isoformat())
        self.store.inputs.append(row)
        return deepcopy(row)

    def start(self):
        self.add(text="agendar")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")

    def final_review(self, *, include_exams=True):
        self.start()
        choices = ["1", "CONFIRM", "1", "CONFIRM", "1" if include_exams else "2", "CONFIRM"]
        if include_exams:
            choices += ["1", "CONFIRM"]
        for choice in choices:
            self.add(choice=choice)
            self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "FINAL_REVIEW")

    def complete(self, **kwargs):
        self.final_review(**kwargs)
        self.add(choice="CONFIRM")
        self.assertEqual(self.worker.tick(), "OFFERED")

    def verify(self, *, evidence=None, value=None):
        return verify_intake_evidence(value or self.store.snapshot(BINDING["session_id"]),
            evidence or self.store.evidence(), app_secret=SECRET, digest_key=KEY, now=self.clock())

    def test_full_signed_intake_promotes_once_and_enters_actual_booking_coordinator(self):
        old = deepcopy(self.normal.old_booked)
        self.assertEqual(self.worker.tick(), "INTAKE_WAIT_USER_MESSAGE")
        self.assertEqual(self.transport.intake_calls, [])
        self.final_review()
        self.assertIsNone(self.normal.view)
        self.assertEqual(self.calendar.reads, 0)
        self.assertEqual(self.calendar.books, [])
        self.add(choice="CONFIRM")
        self.assertEqual(self.worker.tick(), "OFFERED")
        self.assertEqual(self.store.promotions, 1)
        self.assertEqual(self.normal.view["phase"], "OFFERED")
        self.assertEqual(self.normal.view["answers"], self.store.view["state"]["answers"])
        self.assertNotEqual(self.normal.view["binding_hash"], self.store.view["binding_hash"])
        self.assertEqual(self.normal.view["fresh_intake_id"], self.store.view["intake_id"])
        self.assertEqual(self.normal.old_booked, old)
        self.assertEqual(self.calendar.reads, 1)
        self.assertEqual(self.calendar.books, [])
        self.assertEqual([kind for kind, _ in self.transport.normal_calls], ["resume", "offer"])
        for proof in ("selection_event_digest", "confirmation_event_digest", "professional_event_digest"):
            self.assertIsNone(self.normal.view["state"][proof])
        self.assertTrue(self.verify())
        sends = (len(self.transport.intake_calls), len(self.transport.normal_calls))
        self.new_worker().tick()
        self.assertEqual(sends, (len(self.transport.intake_calls), len(self.transport.normal_calls)))
        self.assertEqual(self.store.promotions, 1)

    def test_optional_exams_and_correction_finish_with_only_fresh_confirmed_answers(self):
        self.start()
        self.add(choice="2"); self.worker.tick()
        self.add(choice="CORRECT"); self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "MOTIVE")
        self.assertEqual(self.store.view["state"]["answers"], {})
        for choice in ("3", "CONFIRM", "2", "CONFIRM", "2", "CONFIRM"):
            self.add(choice=choice); self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "FINAL_REVIEW")
        self.add(choice="CONFIRM"); self.worker.tick()
        self.assertTrue(self.verify())
        self.assertEqual(self.normal.view["answers"], dict(motive="revisao_ficticia", visit="retorno", exams="nao"))

    def test_fresh_handoff_books_once_only_after_three_new_signed_session_actions(self):
        old = deepcopy(self.normal.old_booked)
        self.complete()
        completed_intake = deepcopy(self.store.view)
        intake_events = {row["event_digest"] for row in self.store.inputs}
        booking_events = []
        for kind, action_name, phase in (("offer", "SELECT", "SELECTED"),
                ("patient_review", "CONFIRM", "AWAITING_PROFESSIONAL"),
                ("professional_review", "APPROVE", "BOOKED")):
            self.clock.advance(seconds=2)
            prompt = next(m for m in reversed(list(self.normal.messages.values()))
                          if m["message_key"].startswith(kind + ":"))
            action = next(a for a in prompt["actions"] if a["action"] == action_name)
            self.assertEqual(prompt["state"], "ACCEPTED")
            self.assertTrue(action["token"].startswith("NXS8S."))
            self.assertEqual(action["role"], "PROFESSIONAL_TEST" if action_name == "APPROVE" else "PATIENT")
            event = reply(action["token"], timestamp=self.clock(), context=prompt["provider_id"],
                          provider_id="wamid.booking.input." + str(len(booking_events)))
            raw = raw_envelope(event)
            signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
            verified = inspect_session_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
                clinic_id=BINDING["clinic_id"], phone_id=PHONE, sender=PATIENT, now=self.clock())
            self.assertEqual(verified["kind"], "ACTION")
            booking_events.append(verified["event_digest"])
            self.normal.inputs.append(dict(raw=raw, signature=signature, event_digest=verified["event_digest"]))
            self.worker.tick()
            self.assertEqual(self.normal.view["phase"], phase)
            self.assertEqual(len(self.calendar.books), 1 if action_name == "APPROVE" else 0)
        self.assertEqual(len(set(booking_events)), 3)
        self.assertFalse(set(booking_events) & intake_events)
        for field, digest in zip(("selection_event_digest", "confirmation_event_digest",
                                  "professional_event_digest"), booking_events):
            self.assertEqual(self.normal.view["state"][field], digest)
        self.assertEqual(self.calendar.books[0]["phase"], "APPROVED")
        self.assertEqual(self.normal.view["state"]["booking"]["status"], "CONFIRMED")
        self.assertEqual(sum(kind == "confirmed" for kind, _ in self.transport.normal_calls), 1)
        self.assertEqual(self.normal.old_booked, old)
        self.assertEqual(self.store.view, completed_intake)
        self.assertEqual(self.store.promotions, 1)
        # A duplicate final approval and newly constructed coordinators must
        # keep the one acknowledged reservation and confirmation receipt.
        self.normal.inputs.append(deepcopy(self.normal.inputs[-1]))
        self.session = SessionCoordinator(store=self.normal, session_id=BINDING["session_id"], binding=BINDING,
            app_secret=SECRET, digest_key=KEY, transport=self.transport, calendar=self.calendar,
            clock=self.clock, image_authority=self.authority)
        self.new_worker().tick()
        self.assertEqual(self.normal.view["phase"], "BOOKED")
        self.assertEqual(len(self.calendar.books), 1)
        self.assertEqual(sum(kind == "confirmed" for kind, _ in self.transport.normal_calls), 1)
        self.assertEqual(self.normal.old_booked, old)

    def test_status_receipts_consume_inbox_without_changing_prompt_revision_or_sending(self):
        self.start()
        original, prompt, count = deepcopy(self.store.view), self.current_prompt(), len(self.transport.intake_calls)
        for _ in range(2):
            self.add(status=True)
            self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
            self.assertEqual(self.store.view, original)
            self.assertEqual(self.current_prompt(), prompt)
            self.assertEqual(len(self.transport.intake_calls), count)

    def test_v1_free_text_gets_one_contextual_reply_without_answering(self):
        # Contrato V1 do #357/#364: texto livre não fica sem resposta. Cada texto
        # recebe exatamente uma resposta contextual; etapa e respostas não mudam.
        self.worker = self.new_worker(v1_context=True)
        self.start()
        original, count = deepcopy(self.store.view), len(self.transport.intake_calls)
        for step, text in enumerate(("status", "qualquer texto", "continuar"), 1):
            self.add(text=text)
            self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
            state = self.store.view["state"]
            self.assertEqual(state["stage"], original["state"]["stage"])
            self.assertEqual(state["answers"], original["state"]["answers"])
            self.assertIsNotNone(state["conversation"]["reply"])
            self.assertEqual(self.store.view["revision"], original["revision"] + step)
            self.assertEqual(len(self.transport.intake_calls), count + step)
        self.add(status=True)
        before, sends = deepcopy(self.store.view), len(self.transport.intake_calls)
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.transport.intake_calls), sends)
        original = deepcopy(self.store.view)
        self.add(choice="1")
        self.assertEqual(self.worker.tick(), "INTAKE_REVIEW_MOTIVE")
        self.assertEqual(self.store.view["revision"], original["revision"] + 1)
        for choice in ("CONFIRM", "1", "CONFIRM", "2", "CONFIRM", "CONFIRM"):
            self.add(choice=choice); self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "COMPLETE")
        self.assertTrue(self.verify())

    def answer_all_by_buttons(self):
        for choice in ("1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM"):
            self.add(choice=choice)
            self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "FINAL_REVIEW")
        self.add(choice="CONFIRM")
        self.assertEqual(self.worker.tick(), "OFFERED")
        self.assertEqual(self.store.promotions, 1)

    def test_v1_context_switch_is_off_by_default_and_keeps_358_behavior(self):
        # Padrão desligado: abertura composta e texto livre V1 seguem como no #358.
        self.add(text="Oi, quero agendar")
        self.assertEqual(self.worker.tick(), "INTAKE_WAIT_USER_MESSAGE")
        self.assertEqual(self.transport.intake_calls, [])
        self.start()
        before, sends = deepcopy(self.store.view), len(self.transport.intake_calls)
        self.add(text="Prefiro manhã")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.transport.intake_calls), sends)
        self.assertNotIn("conversation", self.store.view["state"])

    def test_rollback_by_switch_off_keeps_active_v1_context_intake_answering_and_replayable(self):
        # Ida (ligado) e volta (desligado) com atendimento em andamento: sem revisão
        # privada, sem silêncio no próximo botão, replay e promoção aceitos.
        self.worker = self.new_worker(v1_context=True)
        self.add(text="Oi, quero agendar")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.add(text="Prefiro manhã")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.assertIsNotNone(self.store.view["state"]["conversation"]["reply"])
        on_sends = len(self.transport.intake_calls)
        self.worker = self.new_worker(v1_context=False)
        before = deepcopy(self.store.view)
        self.add(text="qualquer texto")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.transport.intake_calls), on_sends)
        self.add(choice="1")
        self.assertEqual(self.worker.tick(), "INTAKE_REVIEW_MOTIVE")
        self.assertEqual(len(self.transport.intake_calls), on_sends + 1)
        self.assertIsNone(self.store.view["state"]["conversation"]["reply"])
        self.add(choice="CONFIRM")
        self.worker.tick()
        for choice in ("1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM"):
            self.add(choice=choice)
            self.worker.tick()
        self.add(choice="CONFIRM")
        self.assertEqual(self.worker.tick(), "OFFERED")
        self.assertEqual(self.store.promotions, 1)
        kinds = [r["event_kind"] for r in self.store.evidence()["events"]]
        self.assertIn("INPUT_START", kinds)
        self.assertIn("TEXT_CONTEXT_V1", kinds)
        self.assertTrue(self.verify())

    def test_switch_off_then_on_replays_mixed_history(self):
        self.start()
        self.add(text="Prefiro manhã")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.worker = self.new_worker(v1_context=True)
        self.add(text="prefiro à tarde")
        self.assertEqual(self.worker.tick(), "INTAKE_MOTIVE")
        self.assertIsNotNone(self.store.view["state"]["conversation"]["reply"])
        self.answer_all_by_buttons()
        kinds = [r["event_kind"] for r in self.store.evidence()["events"]]
        self.assertIn("TEXT_CONTEXT_V1", kinds)
        self.assertTrue(self.verify())

    def test_duplicate_signed_input_and_accepted_prompt_survive_worker_restart(self):
        self.start()
        row = self.add(choice="1")
        self.worker.tick()
        before, sends = deepcopy(self.store.view), len(self.transport.intake_calls)
        self.store.inputs.append(row)
        self.assertEqual(self.new_worker().tick(), "INTAKE_REVIEW_MOTIVE")
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.transport.intake_calls), sends)
        self.assertEqual(len(self.store.claims), len(set(self.store.claims)))

    def test_late_action_wrong_context_and_bad_signature_are_durably_noops(self):
        self.start()
        old = self.current_prompt()
        self.add(choice="1"); self.worker.tick()
        before, sends = deepcopy(self.store.view), len(self.transport.intake_calls)
        for kwargs in ({"choice": "2", "prompt": old}, {"choice": "CONFIRM", "context": False},
                       {"choice": "CONFIRM", "invalid": True}):
            self.add(**kwargs)
            self.worker.tick()
            self.assertEqual(self.store.view, before)
            self.assertEqual(len(self.transport.intake_calls), sends)
        labels = [record["event_kind"] for record in self.store.events if record["inbox_event_digest"]][-3:]
        self.assertEqual(labels, ["STALE_ACTION", "STALE_ACTION", "INPUT_REJECTED"])

    def test_unknown_send_and_interrupted_attempt_are_never_retried(self):
        for crash in (False, True):
            with self.subTest(crash=crash):
                self.setUp()
                self.transport.outcome = "UNKNOWN"
                self.transport.raise_after_attempt = crash
                self.add(text="agendar")
                with self.assertRaises((SessionHalted, TimeoutError)):
                    self.worker.tick()
                self.assertEqual(self.current_prompt()["state"], "ATTEMPTED" if crash else "UNKNOWN")
                self.assertEqual(self.new_worker().tick(), "INTAKE_HOLD_MESSAGE_REVIEW")
                self.assertEqual(len(self.transport.intake_calls), 1)
                self.assertEqual(self.calendar.reads, 0)
                self.assertIsNone(self.normal.view)

    def test_every_intake_and_normal_test_message_has_the_original_image(self):
        self.complete(include_exams=False)
        plans = self.transport.intake_calls + [p for _, p in self.transport.normal_calls]
        for planned in plans:
            with self.subTest(message_key=planned["message_key"]):
                self.assertEqual(planned["presentation"]["asset_sha256"], image()["asset_sha256"])
                self.assertEqual(planned["presentation"]["media_id"], image()["media_id"])
                payload = planned["payload"]
                if payload["type"] == "interactive":
                    self.assertEqual(payload["interactive"]["header"]["image"]["id"], image()["media_id"])
                else:
                    self.assertEqual(payload["type"], "image")
                    self.assertEqual(payload["image"]["id"], image()["media_id"])

    def test_replay_rejects_raw_signature_receipt_payload_action_state_or_revision_tampering(self):
        self.complete()
        original = self.store.evidence()
        mutations = []
        changed = deepcopy(original); changed["inbox"][0]["raw"] += b" "; mutations.append(changed)
        changed = deepcopy(original); changed["inbox"][0]["signature"] = "sha256=" + "0"*64; mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["state"] = "UNKNOWN"; mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["payload"]["interactive"]["body"]["text"] += "!"; mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["actions"][0]["choice"] = "2"; mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["presentation_hmac"] = "0"*64; mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["provider_id"] = "wamid.changed"; mutations.append(changed)
        changed = deepcopy(original)
        record = next(r for r in changed["events"] if r["inbox_event_digest"])
        record["to_revision"] += 1; mutations.append(changed)
        changed = deepcopy(original)
        record = next(r for r in changed["events"] if r["inbox_event_digest"])
        record["data"]["state"]["answers"]["motive"] = "limpeza_ficticia"; mutations.append(changed)
        changed = deepcopy(original); changed["inbox"].append(deepcopy(changed["inbox"][0])); mutations.append(changed)
        changed = deepcopy(original); changed["messages"][0]["completed_at"] = (self.clock() + timedelta(seconds=1)).isoformat(); mutations.append(changed)
        for index, evidence in enumerate(mutations):
            with self.subTest(mutation=index):
                self.assertFalse(self.verify(evidence=evidence))
        forged = deepcopy(self.store.view)
        forged["state"]["completion_event_digest"] = "e"*64
        self.assertFalse(self.verify(value=forged))

    def test_final_confirmation_without_valid_replay_cannot_promote_or_query_calendar(self):
        self.final_review()
        # Alter persisted history only after genuine individual answers; a new
        # final click cannot repair the missing historical authentication.
        self.store.inputs[0]["signature"] = "sha256=" + "0"*64
        self.add(choice="CONFIRM")
        with self.assertRaises(SessionHalted):
            self.worker.tick()
        self.assertEqual(self.store.view["state"]["stage"], "COMPLETE")
        self.assertEqual(self.store.promotions, 0)
        self.assertIsNone(self.normal.view)
        self.assertEqual(self.calendar.reads, 0)

    def test_no_image_no_leader_and_expired_intake_cannot_send(self):
        self.add(text="agendar")
        self.store.allow_lock = False
        self.assertEqual(self.worker.tick(), "OTHER_WORKER_ACTIVE")
        self.assertEqual(self.transport.intake_calls, [])
        self.store.allow_lock = True
        self.authority.unavailable = True
        with self.assertRaises(PermissionError):
            self.worker.tick()
        self.assertEqual(self.transport.intake_calls, [])
        self.assertEqual(self.store.messages, {})
        self.clock.advance(days=1)
        self.assertEqual(self.new_worker().tick(), "INTAKE_EXPIRED")
        self.assertEqual(self.transport.intake_calls, [])


if __name__ == "__main__":
    unittest.main()
