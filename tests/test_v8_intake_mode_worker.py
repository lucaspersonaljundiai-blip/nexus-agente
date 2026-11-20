"""Signed V2 intake, durable media recovery and promotion without provider I/O.

The narrated-review catalog below is synthetic and patched only inside tests.
It neither changes the empty production approval catalog nor asserts handset
delivery. Delivery assertions use explicit, locally signed Meta fixtures.
"""
from copy import deepcopy
from datetime import timedelta
import hashlib
import hmac
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import v8_intake_audio as audio_release
from scripts.v8_intake_media import IntakeMediaCoordinator
from scripts.v8_intake_protocol import audio_enabled, initial_state, inspect_incoming
from scripts.v8_intake_worker import FreshIntakeCoordinator, verify_intake_evidence
from scripts.v8_intake_voice_evidence import make_voice_proof, verify_voice_proof
from scripts.v8_live_voice import MODEL_SHA256
from scripts.v8_session_flow import instant
from scripts.v8_session_store import _hash, initial_state as session_initial_state
from scripts.v8_session_worker import SessionHalted
from tests.test_v8_intake_media import audio_receipt
from tests.test_v8_intake_mode import voice
from tests.test_v8_intake_protocol import KEY, NOW, PATIENT, PHONE, SECRET, iso, message, raw_envelope, reply
from tests.test_v8_intake_worker import (
    BINDING, Clock, DurableIntakePort, ImageAuthority, NormalStore, Transport,
)


def synthetic_narrations():
    result = []
    for index, (case, text) in enumerate(audio_release._narration_cases()):
        digest = hashlib.sha256(text.encode()).hexdigest()
        result.append(audio_release.ApprovedNarration(case['stage'], digest,
            hashlib.sha256(('synthetic test narration ' + digest).encode()).hexdigest(),
            100 + index, 'private_assets/local_fixture_' + str(index) + '.mp3.b64'))
    return tuple(result)


class ModePort(DurableIntakePort):
    def __init__(self, clock, normal):
        super().__init__(clock, normal)
        self.view.update(protocol_version=2, state=initial_state(2))
        self.audio, self.voice = {}, {}

    def list_inbox(self, intake_id):
        return deepcopy(self.inputs)

    def evidence(self):
        return dict(super().evidence(), audio=deepcopy(list(self.audio.values())),
                    voice=deepcopy(list(self.voice.values())))

    def promote_once(self, intake_id, *, verify):
        assert self.locked and self.view['state']['stage'] == 'COMPLETE'
        if not verify(self.snapshot(intake_id), self.evidence()):
            return dict(status='DENIED')
        if self.normal.view is not None:
            return dict(status='ALREADY_PROMOTED', session=deepcopy(self.normal.view))
        confirmed = instant(self.view['state']['confirmed_at'])
        immutable = dict(session_id=intake_id, binding=deepcopy(self.view['binding']),
            answers=deepcopy(self.view['state']['answers']), audio_enabled=audio_enabled(self.view['state']),
            confirmed_at=confirmed.isoformat(), expires_at=(confirmed + timedelta(hours=24)).isoformat(),
            self_review_approved=True)
        state = session_initial_state()
        state['last_user_at'] = self.view['state']['confirmed_at']
        self.normal.view = {**immutable, **self.view['binding'], 'binding_hash': _hash(immutable),
            'phase': 'NEEDS_OFFER', 'generation': 0, 'revision': 0, 'state': state,
            'origin_kind': 'FRESH_INTAKE', 'fresh_intake_id': intake_id}
        if immutable['audio_enabled']:
            self.normal.view['audio_protocol_version'] = 2
        self.promotions += 1
        return dict(status='PROMOTED', session=deepcopy(self.normal.view))


class MemoryJournal:
    """Persistent in-memory port; actual SQL guards have independent PG tests."""
    def __init__(self, store, clock):
        self.store, self.clock = store, clock

    def messages(self, identity, *, scope='INTAKE'):
        assert scope == 'INTAKE'
        return deepcopy(list(self.store.audio.values()))

    def current(self, identity, *, scope='INTAKE'):
        assert scope == 'INTAKE'
        return self.store.snapshot(identity)

    def inbox(self, identity, *, scope='INTAKE'):
        assert scope == 'INTAKE'
        return self.store.list_inbox(identity)

    def plan(self, snapshot, descriptor, *, scope, purpose, stage, event_digest):
        row = audio_receipt(snapshot, scope=scope, purpose=purpose, stage=stage,
                            event_digest=event_digest, asset=descriptor)
        row['created_at'] = iso(self.clock())
        key = row['message_key']
        assert key not in self.store.audio
        self.store.audio[key] = row
        return dict(status='PLANNED', message=deepcopy(row))

    def claim(self, snapshot, key, *, scope, event_digest):
        row = self.store.audio[key]
        assert row['state'] == 'PLANNED'
        assert snapshot['revision'] == self.store.view['revision']
        row.update(state='ATTEMPTED', attempted_at=iso(self.clock()))
        return dict(status='CLAIMED', message=deepcopy(row))

    def finish(self, identity, key, *, scope, outcome, provider_id):
        row = self.store.audio[key]
        assert row['state'] == 'ATTEMPTED'
        row.update(state=outcome, provider_id=provider_id, completed_at=iso(self.clock()))
        return dict(status='RECORDED', message=deepcopy(row))

    def voice(self, identity, digest):
        return deepcopy(self.store.voice.get(digest))

    def record_voice(self, snapshot, record):
        digest = record['event_digest']
        assert digest not in self.store.voice
        self.store.voice[digest] = dict(deepcopy(record), created_at=iso(self.clock()))
        return dict(status='RECORDED', voice=deepcopy(self.store.voice[digest]))

    def pending_unclear(self, snapshot):
        return [deepcopy(row) for row in self.store.voice.values()
            if row['proof']['status'] == 'UNCLEAR' and row['proof']['revision'] == snapshot['revision']
            and row['proof']['stage'] == snapshot['state']['stage']]


class LocalAudioAuthority:
    def resolve(self, snapshot, purpose='PROMPT'):
        stage, approval = audio_release._selection(snapshot, purpose)
        if approval is None:
            _, sha256, size = audio_release.STATIC_AUDIO_ASSETS[stage]
        else:
            sha256, size = approval.asset_sha256, approval.asset_size
        return dict(version=1, stage=stage, asset_sha256=sha256, asset_size=size,
                    media_id='9988776655443322', expires_at=iso(NOW + timedelta(days=20)))


class ModeTransport(Transport):
    def __init__(self, fresh, normal):
        super().__init__(fresh, normal)
        self.audio_calls = []
        self.audio_outcome = 'ACCEPTED'
        self.audio_crash = False

    def send_audio_once(self, payload, **kwargs):
        self.audio_calls.append(deepcopy(payload))
        if self.audio_crash:
            raise TimeoutError('Synthetic lost provider response')
        return SimpleNamespace(state=self.audio_outcome,
            provider_id='wamid.audio.' + str(len(self.audio_calls)) if self.audio_outcome == 'ACCEPTED' else None)


class ModeWorkerFixture(unittest.TestCase):
    def setUp(self):
        self.catalog = patch.object(audio_release, 'APPROVED_NARRATIONS', synthetic_narrations())
        self.catalog.start()
        self.addCleanup(self.catalog.stop)
        self.clock = Clock()
        self.normal = NormalStore(self.clock)
        self.store = ModePort(self.clock, self.normal)
        self.transport = ModeTransport(self.store, self.normal)
        self.journal = MemoryJournal(self.store, self.clock)
        self.transcripts, self.recognized = {}, []
        self.media = self.new_media()
        self.session_ticks = 0
        self.session = SimpleNamespace(store=self.normal, tick=self.session_tick)
        self.worker = self.new_worker()

    def session_tick(self):
        assert not self.store.locked
        self.session_ticks += 1
        return 'SESSION_READY'

    def new_media(self):
        def recognize(event, **kwargs):
            self.recognized.append((event['event_digest'], event['kind'], kwargs['stage']))
            return self.transcripts[event['event_digest']]
        return IntakeMediaCoordinator(journal=self.journal, audio_authority=LocalAudioAuthority(),
            transport=self.transport, binding=BINDING, app_secret=SECRET, digest_key=KEY,
            recognizer=recognize, clock=self.clock)

    def new_worker(self):
        return FreshIntakeCoordinator(store=self.store, intake_id=BINDING['session_id'], binding=BINDING,
            app_secret=SECRET, digest_key=KEY, transport=self.transport, session_coordinator=self.session,
            image_authority=ImageAuthority(), media=self.media, clock=self.clock)

    def current_prompt(self):
        return deepcopy(list(self.store.messages.values())[-1])

    def put(self, value, *, status=False, invalid=False):
        raw = raw_envelope(value, status=status)
        signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
            clinic_id=BINDING['clinic_id'], phone_id=PHONE, sender=PATIENT, now=self.clock(), protocol_version=2)
        row = dict(event_digest=event['event_digest'], raw=raw, raw_sha256=hashlib.sha256(raw).hexdigest(),
            signature='sha256=' + '0' * 64 if invalid else signature, created_at=iso(self.clock()))
        self.store.inputs.append(row)
        return deepcopy(row)

    def add(self, *, text=None, choice=None, prompt=None):
        self.clock.advance(seconds=2)
        identifier = 'wamid.input.' + str(len(self.store.inputs))
        if text is not None:
            value = message(text, timestamp=self.clock(), provider_id=identifier)
        else:
            prompt = prompt or self.current_prompt()
            token = next(a['token'] for a in prompt['actions'] if a['choice'] == choice)
            value = reply(token, timestamp=self.clock(), provider_id=identifier, context=prompt['provider_id'])
        return self.put(value)

    def add_voice(self, transcript, *, context=True, timestamp=None, invalid=False):
        self.clock.advance(seconds=2)
        item = voice(context=self.current_prompt()['provider_id'] if context else None,
            timestamp=timestamp or self.clock(), provider_id='wamid.voice.' + str(len(self.store.inputs)))
        row = self.put(item, invalid=invalid)
        self.transcripts[row['event_digest']] = transcript
        return row

    def delivered(self, provider_id, *, invalid=False):
        self.clock.advance(seconds=2)
        return self.put(dict(id=provider_id, recipient_id=PATIENT,
            timestamp=str(int(self.clock().timestamp())), status='delivered'), status=True, invalid=invalid)

    def finish_audio(self, result):
        if result == 'INTAKE_WAIT_AUDIO_DELIVERY':
            row = list(self.store.audio.values())[-1]
            self.delivered(row['provider_id'])
            return self.worker.tick()
        return result

    def start(self, mode='TEXT'):
        self.add(text='agendar')
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.store.messages, {})
        self.assertEqual(self.finish_audio('INTAKE_WAIT_AUDIO_DELIVERY'), 'INTAKE_MODE')
        self.add(choice=mode)
        self.assertEqual(self.finish_audio(self.worker.tick()), 'INTAKE_MOTIVE')

    def choose(self, choice, *, spoken=False):
        if spoken:
            prompt = self.current_prompt()
            index = next(i for i, action in enumerate(prompt['actions']) if action['choice'] == choice)
            self.add_voice(prompt['payload']['interactive']['action']['buttons'][index]['reply']['title'])
        else:
            self.add(choice=choice)
        return self.finish_audio(self.worker.tick())

    def complete(self, mode='TEXT', *, spoken=False):
        self.start(mode)
        for choice in ('1', 'CONFIRM', '2', 'CONFIRM', '2', 'CONFIRM'):
            self.choose(choice, spoken=spoken)
        self.assertEqual(self.store.view['state']['stage'], 'FINAL_REVIEW')
        self.assertEqual(self.choose('CONFIRM', spoken=spoken), 'SESSION_READY')

    def verify(self, evidence=None, snapshot=None):
        return verify_intake_evidence(snapshot or self.store.snapshot(BINDING['session_id']),
            evidence if evidence is not None else self.store.evidence(),
            app_secret=SECRET, digest_key=KEY, now=self.clock())


class ModeWorkerTests(ModeWorkerFixture):
    def test_mode_is_first_image_after_approved_opening_delivery(self):
        self.add(text='agendar')
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.store.view['state']['stage'], 'MODE')
        self.assertIsNone(self.store.view['state']['mode'])
        self.assertEqual(self.transport.intake_calls, [])
        opening = list(self.store.audio.values())[0]
        self.assertEqual(opening['descriptor']['asset_sha256'], audio_release.STATIC_AUDIO_ASSETS['MODE'][1])
        self.delivered(opening['provider_id'], invalid=True)
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.transport.intake_calls, [])
        self.assertEqual(len(self.transport.audio_calls), 1)
        self.delivered(opening['provider_id'])
        self.assertEqual(self.worker.tick(), 'INTAKE_MODE')
        self.assertEqual([a['choice'] for a in self.current_prompt()['actions']], ['AUDIO', 'TEXT'])
        self.assertEqual(len(self.transport.intake_calls), 1)

    def test_text_completion_preserves_explicit_choice_and_has_only_opening_audio(self):
        old = deepcopy(self.normal.old_booked)
        self.complete()
        self.assertTrue(self.verify())
        self.assertFalse(self.normal.view['audio_enabled'])
        self.assertEqual(self.store.view['state']['mode'], 'text')
        self.assertEqual(len(self.transport.audio_calls), 1)
        self.assertEqual(self.store.voice, {})
        self.assertEqual(self.store.promotions, 1)
        self.assertEqual(self.normal.old_booked, old)
        for field in ('selection_event_digest', 'confirmation_event_digest', 'professional_event_digest'):
            self.assertIsNone(self.normal.view['state'][field])
        self.new_worker().tick()
        self.assertEqual(self.store.promotions, 1)
        self.assertEqual(len(self.transport.audio_calls), 1)

    def test_voice_completion_replays_original_notes_and_separate_confirmations(self):
        self.complete('AUDIO', spoken=True)
        self.assertTrue(self.verify())
        self.assertTrue(self.normal.view['audio_enabled'])
        self.assertEqual(self.normal.view['audio_protocol_version'], 2)
        self.assertEqual(len(self.store.voice), 7)
        self.assertEqual(len(self.store.audio), len(self.store.messages))
        self.assertTrue(all(kind == 'VOICE' for _, kind, _ in self.recognized))
        self.assertEqual([e['event_kind'] for e in self.store.events if e['event_kind'].startswith('VOICE_')],
            ['VOICE_1', 'VOICE_CONFIRM', 'VOICE_2', 'VOICE_CONFIRM', 'VOICE_2', 'VOICE_CONFIRM', 'VOICE_CONFIRM'])
        self.assertIsNone(self.normal.view['state']['confirmation_event_digest'])
        self.assertIsNone(self.normal.view['state']['professional_event_digest'])

    def test_opted_in_patient_may_use_buttons_without_changing_audio_preference(self):
        self.complete('AUDIO')
        self.assertTrue(self.verify())
        self.assertEqual(self.store.voice, {})
        self.assertTrue(self.normal.view['audio_enabled'])
        self.assertEqual(len(self.store.audio), len(self.store.messages))

    def test_contextless_voice_needs_real_prior_image_delivery_and_stale_voice_is_noop(self):
        self.start('AUDIO')
        before = deepcopy(self.store.view)
        self.add_voice('avaliação', context=False)
        self.assertEqual(self.worker.tick(), 'INTAKE_MOTIVE')
        self.assertEqual(self.store.view, before)
        self.assertEqual(self.recognized, [])
        self.delivered(self.current_prompt()['provider_id'])
        self.worker.tick()
        self.add_voice('avaliação', context=False)
        self.assertEqual(self.finish_audio(self.worker.tick()), 'INTAKE_REVIEW_MOTIVE')
        self.assertEqual(len(self.recognized), 1)
        before = deepcopy(self.store.view)
        self.add_voice('confirmar', timestamp=NOW)
        self.worker.tick()
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.recognized), 1)

    def test_text_mode_and_mode_selection_never_transcribe_unsolicited_voice(self):
        self.start('TEXT')
        before = deepcopy(self.store.view)
        self.add_voice('avaliação')
        self.worker.tick()
        self.assertEqual(self.store.view, before)
        self.assertEqual(self.recognized, [])
        self.assertEqual(self.store.voice, {})

    def test_unclear_note_is_recovered_once_after_restart_and_blocks_next_answer_until_delivery(self):
        self.start('AUDIO')
        unclear = self.add_voice('uma resposta ambígua')
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.store.view['state']['stage'], 'MOTIVE')
        retry = list(self.store.audio.values())[-1]
        self.assertEqual(retry['purpose'], 'RETRY')
        self.assertEqual(retry['descriptor']['asset_sha256'], audio_release.STATIC_AUDIO_ASSETS['RETRY'][1])
        before, sends = deepcopy(self.store.view), len(self.transport.audio_calls)
        next_answer = self.add(choice='1')
        self.media = self.new_media()
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.store.view, before)
        self.assertNotIn(next_answer['event_digest'], self.store.processed)
        self.assertEqual(len(self.transport.audio_calls), sends)
        self.delivered(retry['provider_id'])
        self.assertEqual(self.finish_audio(self.worker.tick()), 'INTAKE_REVIEW_MOTIVE')
        self.assertEqual(sum(d == unclear['event_digest'] for d, _, _ in self.recognized), 1)
        for choice in ('CONFIRM', '2', 'CONFIRM', '2', 'CONFIRM', 'CONFIRM'):
            self.choose(choice)
        self.assertTrue(self.verify())

    def test_saved_unclear_proof_survives_crash_before_input_commit(self):
        self.start('AUDIO')
        row = self.add_voice('ambígua')
        self.media.prepare_voice(self.store.snapshot(BINDING['session_id']), row,
                                 self.store.list_messages(BINDING['session_id'], with_presentation=True))
        self.assertNotIn(row['event_digest'], self.store.processed)
        self.media = self.new_media()
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), 'INTAKE_WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.finish_audio('INTAKE_WAIT_AUDIO_DELIVERY'), 'INTAKE_MOTIVE')
        self.assertIn(row['event_digest'], self.store.processed)
        self.assertEqual(len(self.recognized), 1)
        self.assertEqual(sum(a['purpose'] == 'RETRY' for a in self.store.audio.values()), 1)

    def test_unknown_audio_from_any_revision_stops_inputs_and_is_never_resent(self):
        self.start('AUDIO')
        row = list(self.store.audio.values())[0]
        row.update(state='UNKNOWN', provider_id=None)
        before, calls = deepcopy(self.store.view), len(self.transport.audio_calls)
        incoming = self.add(choice='1')
        for _ in range(2):
            with self.assertRaisesRegex(SessionHalted, 'AUDIO_ATTEMPT_REQUIRES_REVIEW'):
                self.new_worker().tick()
        self.assertEqual(self.store.view, before)
        self.assertNotIn(incoming['event_digest'], self.store.processed)
        self.assertEqual(len(self.transport.audio_calls), calls)

    def test_recognized_note_is_not_transcribed_twice_after_commit_restart(self):
        self.start('AUDIO')
        row = self.add_voice('avaliação')
        self.assertEqual(self.finish_audio(self.worker.tick()), 'INTAKE_REVIEW_MOTIVE')
        before, sends = deepcopy(self.store.view), len(self.transport.audio_calls)
        self.store.inputs.append(deepcopy(row))
        self.media = self.new_media()
        self.worker = self.new_worker()
        self.worker.tick()
        self.assertEqual(self.store.view, before)
        self.assertEqual(len(self.recognized), 1)
        self.assertEqual(len(self.transport.audio_calls), sends)

    def test_promotion_rejects_missing_reordered_or_forged_audio_delivery(self):
        self.complete()
        original = self.store.evidence()
        changes = []
        changed = deepcopy(original); changed['audio'] = []; changes.append(changed)
        changed = deepcopy(original); changed['audio'][0]['descriptor']['asset_sha256'] = '0' * 64; changes.append(changed)
        changed = deepcopy(original); changed['audio'][0]['state'] = 'UNKNOWN'; changes.append(changed)
        changed = deepcopy(original); changed['messages'][0]['attempted_at'] = changed['audio'][0]['attempted_at']; changes.append(changed)
        delivery = next(i for i, row in enumerate(original['inbox']) if b'"statuses"' in row['raw'])
        changed = deepcopy(original); changed['inbox'][delivery]['signature'] = 'sha256=' + '0' * 64; changes.append(changed)
        for evidence in changes:
            with self.subTest(case=len(evidence['audio'])):
                self.assertFalse(self.verify(evidence))

    def test_promotion_rejects_forged_recognition_wrong_model_and_missing_proof(self):
        self.complete('AUDIO', spoken=True)
        original = self.store.evidence()
        changes = []
        for field, value in (('choice', '3'), ('model_sha256', '0' * 64), ('raw_sha256', '1' * 64),
                             ('prompt_id', 'wamid.other-prompt'), ('revision', 999)):
            changed = deepcopy(original); changed['voice'][0]['proof'][field] = value; changes.append(changed)
        changed = deepcopy(original); changed['voice'][0]['proof_hmac'] = '0' * 64; changes.append(changed)
        changed = deepcopy(original); changed['voice'].pop(); changes.append(changed)
        changed = deepcopy(original); changed['voice'][0]['created_at'] = iso(NOW - timedelta(days=1)); changes.append(changed)
        for evidence in changes:
            self.assertFalse(self.verify(evidence))


class VoiceProofTests(ModeWorkerFixture):
    def proof_fixture(self, *, context=True):
        self.start('AUDIO')
        if not context:
            self.delivered(self.current_prompt()['provider_id'])
            self.worker.tick()
        row = self.add_voice('avaliação', context=context)
        current = self.store.snapshot(BINDING['session_id'])
        messages = self.store.list_messages(BINDING['session_id'], with_presentation=True)
        proof = self.media.prepare_voice(current, row, messages)
        return current, row, messages, proof

    def verify_proof(self, current, row, messages, proof):
        return verify_voice_proof(proof, current, row, messages, self.store.inputs,
            app_secret=SECRET, digest_key=KEY, now=self.clock())

    def test_matching_context_remains_valid_when_callback_arrives_after_recognition(self):
        current, row, messages, proof = self.proof_fixture()
        self.assertIsNone(proof['proof']['delivered_at'])
        self.delivered(self.current_prompt()['provider_id'])
        self.assertEqual(self.verify_proof(current, row, messages, proof), proof['proof'])

    def test_a_contextless_note_cannot_borrow_delivery_first_observed_after_recognition(self):
        current, row, messages, proof = self.proof_fixture(context=False)
        self.assertIsNotNone(proof['proof']['delivered_at'])
        image_id = self.current_prompt()['provider_id'].encode()
        callback = next(r for r in self.store.inputs if b'"statuses"' in r['raw'] and image_id in r['raw'])
        self.clock.advance(seconds=2)
        callback['created_at'] = iso(self.clock())
        with self.assertRaises(PermissionError):
            self.verify_proof(current, row, messages, proof)

    def test_resealed_proof_cannot_claim_a_different_recognizer_model(self):
        current, row, messages, _ = self.proof_fixture()
        with self.assertRaises(PermissionError):
            make_voice_proof(current, row, messages, self.store.inputs,
                app_secret=SECRET, digest_key=KEY, now=self.clock(), model_sha256='0' * 64,
                status='RECOGNIZED', choice='1', transcript='avaliação')

    def test_unclear_proof_cannot_carry_an_answer_and_recognized_proof_needs_transcript(self):
        current, row, messages, _ = self.proof_fixture()
        for status, choice, transcript in (('UNCLEAR', '1', None), ('RECOGNIZED', '1', None),
                                          ('RECOGNIZED', 'CONFIRM', 'confirmar')):
            with self.subTest(status=status, choice=choice), self.assertRaises(PermissionError):
                make_voice_proof(current, row, messages, self.store.inputs,
                    app_secret=SECRET, digest_key=KEY, now=self.clock(), model_sha256=MODEL_SHA256,
                    status=status, choice=choice, transcript=transcript)

    def test_voice_proof_requires_acknowledged_prompt_and_chronological_receipt(self):
        current, row, messages, proof = self.proof_fixture()
        prompt_key = proof['proof']['prompt_key']
        for field, value in (('completed_at', None), ('completed_at', iso(NOW - timedelta(days=1))),
                             ('created_at', iso(NOW + timedelta(days=1))), ('state', 'UNKNOWN')):
            changed = deepcopy(messages)
            prompt = next(m for m in changed if m['message_key'] == prompt_key)
            prompt[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(PermissionError):
                self.verify_proof(current, row, changed, proof)

    def test_raw_envelope_and_event_identity_are_reauthenticated(self):
        current, row, messages, proof = self.proof_fixture()
        for field, value in (('raw', row['raw'] + b' '), ('raw_sha256', '0' * 64),
                             ('event_digest', '1' * 64), ('signature', 'sha256=' + '0' * 64)):
            changed = dict(row, **{field: value})
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.verify_proof(current, changed, messages, proof)
        unexpected = dict(proof, transcript='No raw transcript belongs in this record')
        with self.assertRaises(PermissionError):
            self.verify_proof(current, row, messages, unexpected)


if __name__ == '__main__':
    unittest.main()
