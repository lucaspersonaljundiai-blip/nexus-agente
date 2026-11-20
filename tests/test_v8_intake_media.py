"""Durable media ordering and recovery with synthetic receipts; no providers."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import hmac
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.v8_intake_audio import AudioUnavailable, STATIC_AUDIO_ASSETS
from scripts.v8_intake_media import IntakeMediaCoordinator, MediaJournal
from scripts.v8_media_contract import (
    audio_deadline, audio_fingerprint, audio_key, audio_payload, media_context,
)
from scripts.v8_session_worker import SessionHalted
from scripts.v8_session_protocol import build_message as session_message, sender_digest, session_message_identity
from tests import test_v8_intake_store as store_fixture
from tests import test_v8_session_protocol as session_fixture
from tests.test_v8_intake_mode import versioned, voice
from tests.test_v8_intake_protocol import (
    KEY, NOW, PATIENT, PHONE, SECRET, image, inspect, iso, raw_envelope, receipt, snapshot,
)


def descriptor(stage='MODE', *, expires_at=NOW + timedelta(days=20)):
    _, sha256, size = STATIC_AUDIO_ASSETS[stage]
    return dict(version=1, stage=stage, asset_sha256=sha256, asset_size=size,
                media_id='9988776655443322', expires_at=iso(expires_at))


def audio_session(phase='OFFERED'):
    value = session_fixture.snapshot(phase)
    value.update(audio_enabled=True, audio_protocol_version=2,
        patient_sender=PATIENT, professional_sender=PATIENT, phone_id=PHONE,
        sender_digest=sender_digest(digest_key=KEY, clinic_id=value['clinic_id'], sender=PATIENT),
        confirmed_at=iso(NOW - timedelta(hours=1)), expires_at=iso(NOW + timedelta(hours=23)))
    value['state'].update(last_user_at=iso(NOW), offer_expires_at=iso(NOW + timedelta(minutes=5)),
        options=[dict(slot_id=f'slot-{i}', start=iso(NOW + timedelta(hours=2, minutes=30*i)),
                      end=iso(NOW + timedelta(hours=2, minutes=30*i+20))) for i in range(3)])
    return value


def audio_receipt(current, *, purpose='OPENING', stage=None, scope='INTAKE',
                  state='PLANNED', event_digest=None, asset=None):
    stage = stage or current['state']['stage']
    asset = asset or descriptor('RETRY' if purpose == 'RETRY' else stage)
    context = media_context(current, scope=scope, purpose=purpose, stage=stage, event_digest=event_digest)
    payload, expires = audio_payload(current, asset), audio_deadline(current, asset, scope=scope, stage=stage)
    return dict(scope=scope,
        message_key=audio_key(current, scope=scope, purpose=purpose, stage=stage, event_digest=event_digest),
        intake_revision=current['revision'], stage=stage, purpose=purpose, context_sha256=context,
        descriptor=asset, payload=payload, payload_sha256=audio_fingerprint(payload=payload,
            descriptor=asset, context_sha256=context, scope=scope, purpose=purpose, stage=stage,
            expires_at=expires), expires_at=expires, state=state,
        provider_id='wamid.audio-fixture' if state == 'ACCEPTED' else None,
        created_at=iso(NOW - timedelta(seconds=1)),
        attempted_at=iso(NOW) if state != 'PLANNED' else None,
        completed_at=iso(NOW) if state not in ('PLANNED', 'ATTEMPTED') else None)


def status_row(provider_id='wamid.audio-fixture', status='delivered', *, at=NOW, bad_signature=False):
    value = dict(id=provider_id, recipient_id=PATIENT, timestamp=str(int(at.timestamp())), status=status)
    raw = raw_envelope(value, status=True)
    event = inspect(value, status=True, now=at)
    signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    return dict(event_digest=event['event_digest'], raw=raw,
        signature='sha256=' + '0' * 64 if bad_signature else signature,
        raw_sha256=hashlib.sha256(raw).hexdigest(), created_at=iso(at))


class MediaContractTests(unittest.TestCase):
    def test_opening_is_only_for_mode_and_other_audio_requires_optin(self):
        self.assertTrue(media_context(versioned('MODE'), purpose='OPENING'))
        for current, purpose in ((versioned('MOTIVE'), 'OPENING'),
                                 (versioned('MOTIVE', mode='text'), 'PROMPT'),
                                 (versioned('MODE'), 'PROMPT'),
                                 (versioned('WAIT_USER'), 'OPENING'),
                                 (versioned('COMPLETE'), 'PROMPT')):
            with self.subTest(stage=current['state']['stage'], purpose=purpose), self.assertRaises(PermissionError):
                media_context(current, purpose=purpose)

    def test_retry_identity_is_bound_to_each_original_unclear_event(self):
        current = versioned('MOTIVE')
        first = audio_key(current, purpose='RETRY', event_digest='a' * 64)
        second = audio_key(current, purpose='RETRY', event_digest='b' * 64)
        self.assertNotEqual(first, second)
        with self.assertRaises(PermissionError): media_context(current, purpose='RETRY')
        with self.assertRaises(PermissionError): media_context(current, purpose='PROMPT', event_digest='a' * 64)

    def test_audio_deadline_is_the_shortest_real_authority_window(self):
        current = versioned('MODE')
        expiry = NOW + timedelta(minutes=3)
        self.assertEqual(audio_deadline(current, descriptor(expires_at=expiry)), expiry.isoformat())
        current['expires_at'] = iso(NOW + timedelta(minutes=1))
        self.assertEqual(audio_deadline(current, descriptor(expires_at=expiry)),
                         (NOW + timedelta(minutes=1)).isoformat())
        current['state']['last_user_at'] = None
        with self.assertRaises(PermissionError): audio_deadline(current, descriptor())

    def test_session_audio_uses_the_image_message_semantics_across_bookkeeping(self):
        current = audio_session()
        identity = session_message_identity(current, 'offer')
        plan = session_message(current, 'offer', KEY, PATIENT)
        self.assertEqual(identity['message_key'], plan['message_key'])
        self.assertEqual(identity['request_hash'], plan['actions'][0]['request_hash'])
        changed = deepcopy(current)
        changed['revision'] += 3
        changed['state'].update(last_user_at=iso(NOW + timedelta(minutes=1)),
            status_event_digest='d' * 64, access_status='TOKEN_WAIT',
            next_calendar_check_at=iso(NOW + timedelta(minutes=2)))
        self.assertEqual(session_message_identity(changed, 'offer'), identity)
        self.assertEqual(audio_key(changed, scope='SESSION', stage='OFFER'),
                         audio_key(current, scope='SESSION', stage='OFFER'))
        changed['state']['offer_expires_at'] = iso(NOW + timedelta(minutes=4))
        self.assertNotEqual(audio_key(changed, scope='SESSION', stage='OFFER'),
                            audio_key(current, scope='SESSION', stage='OFFER'))

    def test_status_audio_changes_only_with_its_canonical_request(self):
        current = audio_session()
        current['state']['status_event_digest'] = 'a' * 64
        original = audio_key(current, scope='SESSION', stage='STATUS')
        current['revision'] += 1
        current['state']['last_user_at'] = iso(NOW + timedelta(seconds=1))
        self.assertEqual(audio_key(current, scope='SESSION', stage='STATUS'), original)
        current['state']['status_event_digest'] = 'b' * 64
        self.assertNotEqual(audio_key(current, scope='SESSION', stage='STATUS'), original)

    def test_session_audio_cannot_outlive_the_offered_action(self):
        current = audio_session()
        self.assertEqual(audio_deadline(current, descriptor(), scope='SESSION', stage='OFFER'),
                         (NOW + timedelta(minutes=5)).isoformat())
        with self.assertRaises(PermissionError):
            media_context(current, scope='SESSION', stage='PROFESSIONAL_REVIEW')


class MediaJournalTests(unittest.TestCase):
    def test_planned_payload_is_persisted_before_any_claim(self):
        current = versioned('MODE')
        planned = audio_receipt(current)
        cursor = store_fixture.Cursor([('INSERT INTO nexus_v7_test.v8_intake_audio_outbox', [])])
        store, connection = store_fixture.store_for(cursor)
        journal = MediaJournal(store)
        with patch.object(journal, '_parent', return_value=current), \
                patch.object(journal, '_audio', side_effect=[None, planned]), \
                patch.object(store, '_now', return_value=NOW):
            result = journal.plan(current, descriptor(), purpose='OPENING')
        self.assertEqual(result, {'status': 'PLANNED', 'message': planned})
        self.assertEqual(connection.commits, 1)
        self.assertEqual(json.loads(cursor.queries[0][1][8]), planned['payload'])
        self.assertFalse(any('UPDATE' in sql for sql, _ in cursor.queries))

    def test_claim_and_unknown_acknowledgement_do_not_repeat_writes(self):
        current = versioned('MODE')
        planned, attempted = audio_receipt(current), audio_receipt(current, state='ATTEMPTED')
        cursor = store_fixture.Cursor([("SET state='ATTEMPTED'", [])])
        store, connection = store_fixture.store_for(cursor, commit_fails=True)
        journal = MediaJournal(store)
        with patch.object(journal, '_parent', return_value=current), \
                patch.object(journal, '_audio', side_effect=[planned, attempted]), \
                patch.object(store, '_now', return_value=NOW):
            result = journal.claim(current, planned['message_key'])
        self.assertEqual(result['status'], 'COMMIT_UNKNOWN_NO_RETRY')
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(cursor.queries), 1)

    def test_accepted_attempted_unknown_and_rejected_are_never_claimed_again(self):
        for state in ('ACCEPTED', 'ATTEMPTED', 'UNKNOWN', 'REJECTED'):
            store, connection = store_fixture.store_for()
            journal, current = MediaJournal(store), versioned('MODE')
            old = audio_receipt(current, state=state)
            with self.subTest(state=state), patch.object(journal, '_parent', return_value=current), \
                    patch.object(journal, '_audio', return_value=old):
                result = journal.claim(current, old['message_key'])
            self.assertEqual(result['status'], 'ALREADY_CLAIMED')
            self.assertFalse(connection.cur.queries)
            self.assertEqual(connection.commits, 0)

    def test_unknown_send_cannot_be_relabelled_as_accepted(self):
        store, connection = store_fixture.store_for()
        journal, current = MediaJournal(store), versioned('MODE')
        old = audio_receipt(current, state='UNKNOWN')
        with patch.object(journal, '_audio', return_value=old):
            same = journal.finish(current['intake_id'], old['message_key'], outcome='UNKNOWN')
            changed = journal.finish(current['intake_id'], old['message_key'],
                outcome='ACCEPTED', provider_id='wamid.replacement')
        self.assertEqual(same['status'], 'ALREADY_RECORDED')
        self.assertEqual(changed['status'], 'CONFLICT')
        self.assertFalse(connection.cur.queries)

    def test_session_planned_audio_can_be_claimed_after_bookkeeping_only(self):
        original = audio_session()
        asset = {**descriptor(), 'stage': 'OFFER'}
        with patch('scripts.v8_intake_audio.validate_descriptor', side_effect=lambda value: deepcopy(value)):
            planned = audio_receipt(original, purpose='PROMPT', stage='OFFER', scope='SESSION', asset=asset)
        attempted = {**planned, 'state': 'ATTEMPTED', 'attempted_at': iso(NOW)}
        current = deepcopy(original)
        current['revision'] += 1
        current['state']['status_event_digest'] = 'c' * 64
        cursor = store_fixture.Cursor([("SET state='ATTEMPTED'", [])])
        store, connection = store_fixture.store_for(cursor)
        journal = MediaJournal(store)
        with patch.object(journal, '_parent', return_value=current), \
                patch.object(journal, '_audio', side_effect=[planned, attempted]), \
                patch.object(store, '_now', return_value=NOW):
            result = journal.claim(current, planned['message_key'], scope='SESSION')
        self.assertEqual(result['status'], 'CLAIMED')
        self.assertEqual(result['message']['intake_revision'], original['revision'])
        self.assertEqual(connection.commits, 1)

        current['state']['offer_expires_at'] = iso(NOW + timedelta(minutes=4))
        store, connection = store_fixture.store_for()
        journal = MediaJournal(store)
        with patch.object(journal, '_parent', return_value=current), \
                patch.object(journal, '_audio', return_value=planned):
            result = journal.claim(current, planned['message_key'], scope='SESSION')
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(connection.commits, 0)
        self.assertFalse(connection.cur.queries)


class MediaCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.current = versioned('MODE')
        self.planned = audio_receipt(self.current)
        self.attempted = audio_receipt(self.current, state='ATTEMPTED')
        self.accepted = audio_receipt(self.current, state='ACCEPTED')
        self.events = []
        self.journal = Mock(spec=MediaJournal)
        self.journal.messages.return_value = []
        self.journal.inbox.return_value = []
        self.journal.pending_unclear.return_value = []
        self.journal.plan.side_effect = lambda *a, **k: self.event('plan', dict(status='PLANNED', message=self.planned))
        self.journal.claim.side_effect = lambda *a, **k: self.event('claim', dict(status='CLAIMED', message=self.attempted))
        self.journal.current.side_effect = lambda *a, **k: self.event('read_current', deepcopy(self.current))
        self.journal.finish.side_effect = lambda *a, **k: self.event('finish', dict(status='RECORDED', message=self.accepted))
        self.authority = Mock()
        self.authority.resolve.return_value = descriptor()
        self.transport = Mock()
        self.transport.send_audio_once.side_effect = lambda *a, **k: self.event(
            'send', SimpleNamespace(state='ACCEPTED', provider_id='wamid.audio-fixture'))
        self.media = IntakeMediaCoordinator(journal=self.journal, audio_authority=self.authority,
            transport=self.transport, binding=dict(sender=PATIENT, phone_id=PHONE),
            app_secret=SECRET, digest_key=KEY, clock=lambda: self.now)

    def event(self, name, result):
        self.events.append(name)
        return result

    def test_claim_and_current_read_precede_send_and_delivery_is_required(self):
        self.assertEqual(self.media.before_prompt(self.current), 'WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.events, ['plan', 'claim', 'read_current', 'send', 'finish'])
        self.journal.messages.return_value = [self.accepted]
        self.assertEqual(self.media.before_prompt(self.current), 'WAIT_AUDIO_DELIVERY')
        self.assertEqual(self.transport.send_audio_once.call_count, 1)
        self.journal.inbox.return_value = [status_row(status='sent')]
        self.assertEqual(self.media.before_prompt(self.current), 'WAIT_AUDIO_DELIVERY')
        self.journal.inbox.return_value = [status_row()]
        self.assertEqual(self.media.before_prompt(self.current), 'READY')
        self.assertEqual(self.transport.send_audio_once.call_count, 1)

    def test_unsigned_delivery_cannot_release_the_image_prompt(self):
        self.journal.messages.return_value = [self.accepted]
        self.journal.inbox.return_value = [status_row(bad_signature=True)]
        self.assertEqual(self.media.before_prompt(self.current), 'WAIT_AUDIO_DELIVERY')
        self.transport.send_audio_once.assert_not_called()

    def test_delivery_cannot_predate_the_audio_attempt(self):
        self.journal.messages.return_value = [self.accepted]
        self.journal.inbox.return_value = [status_row(at=NOW - timedelta(seconds=1))]
        self.assertEqual(self.media.before_prompt(self.current), 'WAIT_AUDIO_DELIVERY')
        self.transport.send_audio_once.assert_not_called()

    def test_future_or_reversed_audio_acknowledgement_cannot_release_the_image(self):
        for change in ({'completed_at': iso(NOW + timedelta(seconds=1))},
                       {'attempted_at': iso(NOW - timedelta(seconds=2))}):
            self.journal.messages.return_value = [{**self.accepted, **change}]
            self.journal.inbox.return_value = [status_row()]
            with self.subTest(change=change), self.assertRaisesRegex(SessionHalted, 'AUDIO_RECEIPT_TIMING_INVALID'):
                self.media.before_prompt(self.current)
        self.transport.send_audio_once.assert_not_called()

    def test_context_change_after_claim_prevents_provider_send(self):
        changed = deepcopy(self.current)
        changed['revision'] += 1
        self.journal.current.side_effect = lambda *a, **k: self.event('read_current', changed)
        with self.assertRaisesRegex(SessionHalted, 'AUDIO_CONTEXT_CHANGED_AFTER_CLAIM'):
            self.media.before_prompt(self.current)
        self.assertEqual(self.events, ['plan', 'claim', 'read_current'])
        self.transport.send_audio_once.assert_not_called()
        self.journal.finish.assert_not_called()

    def test_expiry_between_claim_and_send_prevents_provider_send(self):
        def current(*args, **kwargs):
            self.now = NOW + timedelta(days=3)
            return deepcopy(self.current)
        self.journal.current.side_effect = current
        with self.assertRaisesRegex(SessionHalted, 'AUDIO_CONTEXT_CHANGED_AFTER_CLAIM'):
            self.media.before_prompt(self.current)
        self.transport.send_audio_once.assert_not_called()

    def test_lost_claim_acknowledgement_prevents_send(self):
        self.journal.claim.side_effect = None
        self.journal.claim.return_value = {'status': 'COMMIT_UNKNOWN_NO_RETRY'}
        with self.assertRaisesRegex(SessionHalted, 'AUDIO_CLAIM_NOT_ACKNOWLEDGED'):
            self.media.before_prompt(self.current)
        self.transport.send_audio_once.assert_not_called()

    def test_unknown_provider_result_is_recorded_once_and_is_never_resent(self):
        self.transport.send_audio_once.side_effect = lambda *a, **k: self.event(
            'send', SimpleNamespace(state='UNKNOWN', provider_id=None))
        with self.assertRaisesRegex(SessionHalted, 'AUDIO_SEND_REQUIRES_REVIEW'):
            self.media.before_prompt(self.current)
        self.journal.finish.assert_called_once_with(self.current['intake_id'], self.planned['message_key'],
            scope='INTAKE', outcome='UNKNOWN', provider_id=None)
        self.journal.messages.return_value = [audio_receipt(self.current, state='UNKNOWN')]
        with self.assertRaisesRegex(SessionHalted, 'AUDIO_ATTEMPT_REQUIRES_REVIEW'):
            self.media.before_prompt(self.current)
        self.assertEqual(self.transport.send_audio_once.call_count, 1)

    def test_corrupt_or_wrong_context_receipt_is_never_sent_or_counted_as_delivered(self):
        for change in ({'payload_sha256': '0' * 64}, {'context_sha256': '1' * 64},
                       {'purpose': 'RETRY'}, {'intake_revision': self.current['revision'] + 1}):
            self.journal.messages.return_value = [{**self.accepted, **change}]
            self.journal.inbox.return_value = [status_row()]
            with self.subTest(change=change), self.assertRaisesRegex(SessionHalted, 'AUDIO_PLAN_MISMATCH'):
                self.media.before_prompt(self.current)
        self.transport.send_audio_once.assert_not_called()

    def test_missing_approved_narration_blocks_without_synthesis_or_send(self):
        self.authority.resolve.side_effect = AudioUnavailable('APPROVED_NARRATION_REQUIRED')
        self.assertEqual(self.media.before_prompt(versioned('REVIEW_MOTIVE')), 'APPROVED_NARRATION_REQUIRED')
        self.journal.plan.assert_not_called()
        self.transport.send_audio_once.assert_not_called()
        self.authority.resolve_session.side_effect = AudioUnavailable('APPROVED_NARRATION_REQUIRED')
        session = audio_session()
        self.assertEqual(self.media.before_session(session, 'offer'), 'APPROVED_NARRATION_REQUIRED')
        self.assertEqual(self.media.before_session(session, 'professional_review'), 'READY')
        self.transport.send_audio_once.assert_not_called()

    def test_text_optin_does_not_emit_question_audio(self):
        self.assertEqual(self.media.before_prompt(versioned('MOTIVE', mode='text')), 'READY')
        self.authority.resolve.assert_not_called()
        self.transport.send_audio_once.assert_not_called()

    def test_pending_unclear_survives_restart_and_old_uncertainty_is_not_hidden(self):
        current = versioned('MOTIVE')
        proof = dict(event_digest='a' * 64, proof=dict(status='UNCLEAR', choice=None,
            revision=current['revision'], stage='MOTIVE'))
        self.journal.pending_unclear.return_value = [proof]
        self.assertEqual(self.media.voice_pending_unclear(current), [proof])
        for state in ('ATTEMPTED', 'UNKNOWN', 'REJECTED'):
            self.journal.messages.return_value = [dict(state=state, intake_revision=0)]
            with self.subTest(state=state), self.assertRaisesRegex(SessionHalted, 'AUDIO_ATTEMPT_REQUIRES_REVIEW'):
                self.media.voice_pending_unclear(current)

    def test_session_uncertainty_from_an_earlier_revision_blocks_new_audio(self):
        current = audio_session()
        for state in ('ATTEMPTED', 'UNKNOWN', 'REJECTED'):
            self.journal.messages.return_value = [dict(state=state, intake_revision=0)]
            with self.subTest(state=state):
                self.assertEqual(self.media.session_blocked(current), 'AUDIO_ATTEMPT_REQUIRES_REVIEW')
                self.assertEqual(self.media.before_session(current, 'offer'), 'AUDIO_ATTEMPT_REQUIRES_REVIEW')
        self.authority.resolve_session.assert_not_called()
        self.transport.send_audio_once.assert_not_called()
        self.journal.plan.assert_not_called()
        self.assertIsNone(self.media.session_blocked({**current, 'audio_enabled': False}))

    def test_session_accepted_audio_survives_status_revisions_without_resend(self):
        current = audio_session()
        asset = {**descriptor(), 'stage': 'OFFER'}
        # The session narrator is deliberately unreleased. This unit seam
        # tests durable receipt identity only; it never approves a real asset.
        with patch('scripts.v8_intake_audio.validate_descriptor', side_effect=lambda value: deepcopy(value)):
            accepted = audio_receipt(current, purpose='PROMPT', stage='OFFER', scope='SESSION',
                                     state='ACCEPTED', asset=asset)
            self.journal.messages.return_value = [accepted]
            self.assertEqual(self.media.before_session(current, 'offer'), 'WAIT_AUDIO_DELIVERY')
            current['revision'] += 2
            current['state'].update(last_user_at=iso(NOW + timedelta(seconds=1)), status_event_digest='b' * 64)
            self.now = NOW + timedelta(seconds=2)
            self.journal.inbox.return_value = [status_row()]
            self.assertEqual(self.media.before_session(current, 'offer'), 'READY')
        self.authority.resolve_session.assert_not_called()
        self.transport.send_audio_once.assert_not_called()
        self.journal.plan.assert_not_called()


class VoicePreparationTests(unittest.TestCase):
    def setUp(self):
        self.journal = Mock(spec=MediaJournal)
        self.journal.voice.return_value = None
        self.journal.inbox.return_value = [status_row(provider_id='wamid.prompt')]
        self.journal.record_voice.side_effect = lambda current, record: dict(
            status='RECORDED', voice={**record, 'created_at': iso(NOW)})
        self.recognizer = Mock(return_value='confirmo')
        self.media = IntakeMediaCoordinator(journal=self.journal, audio_authority=Mock(),
            transport=Mock(), binding=dict(sender=PATIENT, phone_id=PHONE),
            app_secret=SECRET, digest_key=KEY, recognizer=self.recognizer, clock=lambda: NOW)

    def fixtures(self, stage):
        current = versioned(stage)
        message = receipt(current, presentation=image())
        message.update(intake_revision=current['revision'], stage=stage,
            created_at=iso(NOW - timedelta(seconds=3)), completed_at=iso(NOW - timedelta(seconds=1)))
        raw = raw_envelope(voice())
        from scripts.v8_intake_protocol import inspect_incoming
        signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
            clinic_id=current['clinic_id'], phone_id=PHONE, sender=PATIENT, now=NOW, protocol_version=2)
        row = dict(raw=raw, signature=signature, raw_sha256=hashlib.sha256(raw).hexdigest(),
                   event_digest=event['event_digest'], created_at=iso(NOW))
        return current, row, message

    def test_final_review_recognition_keeps_original_stage_and_voice_event(self):
        current, row, message = self.fixtures('FINAL_REVIEW')
        record = self.media.prepare_voice(current, row, [message])
        self.assertEqual(record['proof']['stage'], 'FINAL_REVIEW')
        self.assertEqual(record['proof']['choice'], 'CONFIRM')
        self.assertEqual(record['event_digest'], row['event_digest'])
        self.assertEqual(self.recognizer.call_args.kwargs['stage'], 'review_motive')
        self.assertNotIn('transcript', record['proof'])

    def test_unrecognized_content_is_recorded_once_as_unclear_without_an_answer(self):
        current, row, message = self.fixtures('MOTIVE')
        self.recognizer.return_value = 'uma frase fora das opções'
        record = self.media.prepare_voice(current, row, [message])
        self.assertEqual(record['proof']['status'], 'UNCLEAR')
        self.assertIsNone(record['proof']['choice'])
        self.assertNotIn('transcript', record['proof'])
        self.journal.voice.return_value = record
        self.assertEqual(self.media.prepare_voice(current, row, [message]), record)
        self.assertEqual(self.recognizer.call_count, 1)
        self.assertEqual(self.journal.record_voice.call_count, 1)

    def test_recognition_exception_is_bounded_to_unclear(self):
        current, row, message = self.fixtures('MOTIVE')
        self.recognizer.side_effect = ValueError('Synthetic undecodable note')
        record = self.media.prepare_voice(current, row, [message])
        self.assertEqual(record['proof']['status'], 'UNCLEAR')
        self.assertIsNone(record['proof']['choice'])


if __name__ == '__main__':
    unittest.main()
