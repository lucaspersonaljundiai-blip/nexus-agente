"""Owner-only, durable voice sidecar for versioned intakes and their sessions.

Each send is claimed before provider I/O. Uncertain sends are never repeated.
Voice recognition consumes original signed bytes; it never constructs a Meta
button or substitutes an artificial message for the participant's voice note.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from .v8_intake_protocol import audio_enabled, protocol_version, verify_voice_reply
from .v8_intake_store import V8IntakeStore, _AUDIO_COLUMNS, _audio_message_row
from .v8_media_contract import media_context
from .v8_media_contract import audio_deadline, audio_fingerprint, audio_key, audio_payload
from .v8_session_store import V8SessionStore, _Denied, _digest, _iso, _json, _require, _time


def recover_audio_ack(journal, identity, scope, claim, outcome, result):
    """Only recover the exact known audio receipt; never send again."""
    if outcome.state!='ACCEPTED':
        return False
    if result.get('status')=='RECORDED':
        return True
    if result.get('status') not in ('COMMIT_UNKNOWN_NO_RETRY','ALREADY_RECORDED'):
        return False
    before=claim.get('message')
    if not isinstance(before,dict) or before.get('state')!='ATTEMPTED' or before.get('scope')!=scope:
        return False
    if not isinstance(outcome.provider_id,str) or not before.get('attempted_at'):
        return False
    immutable=('scope','message_key','intake_revision','stage','purpose','context_sha256',
               'descriptor','payload','payload_sha256','expires_at','created_at','attempted_at')
    def read():
        matches=[m for m in journal.messages(identity,scope=scope) if m['message_key']==before['message_key']]
        if len(matches)!=1 or not all(k in before and k in matches[0] and before[k]==matches[0][k] for k in immutable):
            return None
        return matches[0]
    def accepted(row):
        return row is not None and row.get('state')=='ACCEPTED' and row.get('provider_id')==outcome.provider_id and row.get('completed_at') is not None
    after=read()
    if accepted(after):
        return True
    if (result.get('status')!='COMMIT_UNKNOWN_NO_RETRY' or after is None
            or after.get('state')!='ATTEMPTED' or after.get('provider_id') is not None
            or after.get('completed_at') is not None):
        return False
    retry=journal.finish(identity,before['message_key'],scope=scope,outcome='ACCEPTED',provider_id=outcome.provider_id)
    return retry.get('status') in ('RECORDED','ALREADY_RECORDED','COMMIT_UNKNOWN_NO_RETRY') and accepted(read())


def utcnow():
    return datetime.now(timezone.utc)


class MediaJournal:
    def __init__(self, intake_store):
        if not isinstance(intake_store, V8IntakeStore):
            raise TypeError('Private intake store required')
        self.store = intake_store

    @staticmethod
    def _parent(cur, identity, scope, *, locked=False):
        intake = V8IntakeStore._intake(cur, identity, locked=locked)
        _require(intake is not None and protocol_version(intake['state']) == 2
            and intake.get('protocol_version') == 2, 'versioned_intake_required')
        if scope == 'INTAKE':
            return intake
        _require(scope == 'SESSION', 'exact_audio_scope_required')
        session = V8SessionStore._session(cur, identity, locked=locked)
        _require(session is not None and session['audio_enabled'] is True
            and intake['state']['stage'] == 'COMPLETE'
            and intake['state'].get('mode') == 'audio'
            and session['binding'] == intake['binding']
            and session['answers'] == intake['state']['answers'], 'chosen_audio_origin_required')
        cur.execute('SELECT origin_kind,fresh_intake_id FROM nexus_v7_test.v8_session_sessions '
                    'WHERE session_id=%s', (identity,))
        _require(cur.fetchone() == ('FRESH_INTAKE', identity), 'fresh_audio_origin_required')
        return session

    @staticmethod
    def _audio(cur, identity, scope, key, *, locked=False):
        cur.execute('SELECT ' + _AUDIO_COLUMNS + ' FROM nexus_v7_test.v8_intake_audio_outbox '
            'WHERE intake_id=%s AND scope=%s AND message_key=%s' + (' FOR UPDATE' if locked else ''),
            (identity, scope, key))
        return _audio_message_row(cur.fetchone())

    def messages(self, identity, *, scope='INTAKE'):
        def read(cur):
            self._parent(cur, identity, scope)
            cur.execute('SELECT ' + _AUDIO_COLUMNS + ' FROM nexus_v7_test.v8_intake_audio_outbox '
                'WHERE intake_id=%s AND scope=%s ORDER BY created_at,message_key', (identity, scope))
            return [_audio_message_row(row) for row in cur.fetchall()]
        return self.store._read(read)

    def current(self, identity, *, scope='INTAKE'):
        return self.store._read(lambda cur: self._parent(cur, identity, scope))

    def inbox(self, identity, *, scope='INTAKE'):
        def read(cur):
            self._parent(cur, identity, scope)
            table, key = ('v8_intake_inbox', 'intake_id') if scope == 'INTAKE' else ('v8_session_inbox', 'session_id')
            cur.execute('SELECT event_digest,raw,signature,raw_sha256,created_at FROM nexus_v7_test.'
                + table + ' WHERE ' + key + '=%s ORDER BY created_at,event_digest', (identity,))
            return [dict(event_digest=r[0], raw=bytes(r[1]), signature=r[2], raw_sha256=r[3],
                created_at=_iso(r[4])) for r in cur.fetchall()]
        return self.store._read(read)

    def plan(self, snapshot, descriptor, *, scope='INTAKE', purpose='PROMPT', stage=None, event_digest=None):
        identity = snapshot['intake_id' if scope == 'INTAKE' else 'session_id']
        stage = stage or snapshot['state']['stage']
        if scope == 'INTAKE':
            from .v8_intake_audio import validate_descriptor_for_snapshot
            validate_descriptor_for_snapshot(descriptor, snapshot, purpose=purpose)
        _require(descriptor.get('stage') == ('RETRY' if purpose == 'RETRY' else stage),
                 'exact_audio_stage_required')
        context = media_context(snapshot, scope=scope, purpose=purpose, stage=stage, event_digest=event_digest)
        key = audio_key(snapshot, scope=scope, purpose=purpose, stage=stage, event_digest=event_digest)
        payload, expires = audio_payload(snapshot, descriptor), audio_deadline(
            snapshot, descriptor, scope=scope, stage=stage)
        fingerprint = audio_fingerprint(payload=payload, descriptor=descriptor, context_sha256=context,
            purpose=purpose, scope=scope, stage=stage, expires_at=expires)
        def action(cur):
            current = self._parent(cur, identity, scope, locked=True)
            _require(current['revision'] == snapshot['revision'] and media_context(current,
                scope=scope, purpose=purpose, stage=stage, event_digest=event_digest) == context,
                'audio_context_changed')
            _require(self.store._now(cur) < _time(expires), 'audio_window_expired')
            previous = self._audio(cur, identity, scope, key, locked=True)
            if previous:
                return dict(status='ALREADY_PLANNED' if previous['payload_sha256'] == fingerprint
                    else 'CONFLICT', message=previous), False
            if purpose == 'RETRY':
                cur.execute('SELECT proof_json FROM nexus_v7_test.v8_intake_voice '
                    'WHERE intake_id=%s AND event_digest=%s', (identity, event_digest))
                voice = cur.fetchone()
                _require(voice is not None and voice[0].get('status') == 'UNCLEAR'
                    and voice[0].get('revision') == current['revision'], 'unclear_voice_evidence_required')
            cur.execute('INSERT INTO nexus_v7_test.v8_intake_audio_outbox '
                '(intake_id,scope,message_key,intake_revision,stage,purpose,context_sha256,'
                'descriptor_json,payload_json,payload_sha256,expires_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s)',
                (identity, scope, key, current['revision'], stage, purpose, context,
                 _json(descriptor), _json(payload), fingerprint, _time(expires)))
            return dict(status='PLANNED', message=self._audio(cur, identity, scope, key)), True
        return self.store._write(action)

    def claim(self, snapshot, key, *, scope='INTAKE', event_digest=None):
        identity = snapshot['intake_id' if scope == 'INTAKE' else 'session_id']
        def action(cur):
            current = self._parent(cur, identity, scope, locked=True)
            message = self._audio(cur, identity, scope, key, locked=True)
            _require(message is not None, 'audio_plan_required')
            if message['state'] != 'PLANNED':
                return dict(status='ALREADY_CLAIMED', message=message), False
            expected = media_context(current, scope=scope, purpose=message['purpose'],
                stage=message['stage'], event_digest=event_digest)
            _require(current['revision'] == snapshot['revision']
                and (message['intake_revision'] == current['revision'] if scope == 'INTAKE'
                     else message['intake_revision'] <= current['revision'])
                and expected == message['context_sha256'], 'audio_context_changed')
            _require(self.store._now(cur) < _time(message['expires_at']), 'audio_window_expired')
            cur.execute("UPDATE nexus_v7_test.v8_intake_audio_outbox SET state='ATTEMPTED',"
                'attempted_at=clock_timestamp() WHERE intake_id=%s AND scope=%s AND message_key=%s',
                (identity, scope, key))
            return dict(status='CLAIMED', message=self._audio(cur, identity, scope, key)), True
        return self.store._write(action)

    def finish(self, identity, key, *, scope='INTAKE', outcome, provider_id=None):
        def action(cur):
            _require(outcome in ('ACCEPTED', 'REJECTED', 'UNKNOWN'), 'exact_audio_outcome_required')
            from .v8_session_store import _WAMID
            _require((outcome == 'ACCEPTED' and type(provider_id) is str and _WAMID.fullmatch(provider_id) is not None)
                or (outcome != 'ACCEPTED' and provider_id is None), 'exact_audio_receipt_required')
            message = self._audio(cur, identity, scope, key, locked=True)
            _require(message is not None, 'audio_plan_required')
            if message['state'] != 'ATTEMPTED':
                return dict(status='ALREADY_RECORDED' if (message['state'], message['provider_id'])
                    == (outcome, provider_id) else 'CONFLICT', message=message), False
            cur.execute('UPDATE nexus_v7_test.v8_intake_audio_outbox SET state=%s,provider_id=%s,'
                'completed_at=clock_timestamp() WHERE intake_id=%s AND scope=%s AND message_key=%s',
                (outcome, provider_id, identity, scope, key))
            return dict(status='RECORDED', message=self._audio(cur, identity, scope, key)), True
        return self.store._write(action)

    def voice(self, identity, event_digest):
        def read(cur):
            cur.execute('SELECT proof_json,proof_hmac,created_at FROM nexus_v7_test.v8_intake_voice '
                'WHERE intake_id=%s AND event_digest=%s', (identity, event_digest))
            row = cur.fetchone()
            return (dict(event_digest=event_digest, proof=row[0], proof_hmac=row[1],
                         created_at=_iso(row[2])) if row else None)
        return self.store._read(read)

    def pending_unclear(self, snapshot):
        if protocol_version(snapshot['state']) != 2 or not audio_enabled(snapshot['state']):
            return []
        identity = snapshot['intake_id']
        def read(cur):
            current = self._parent(cur, identity, 'INTAKE')
            _require(current['revision'] == snapshot['revision']
                and current['state']['stage'] == snapshot['state']['stage'], 'voice_context_changed')
            cur.execute('SELECT event_digest,proof_json,proof_hmac,created_at '
                'FROM nexus_v7_test.v8_intake_voice WHERE intake_id=%s '
                "AND proof_json->>'status'='UNCLEAR' AND proof_json->>'revision'=%s "
                "AND proof_json->>'stage'=%s ORDER BY created_at,event_digest",
                (identity, str(current['revision']), current['state']['stage']))
            return [dict(event_digest=r[0], proof=r[1], proof_hmac=r[2], created_at=_iso(r[3]))
                    for r in cur.fetchall()]
        return self.store._read(read)

    def record_voice(self, snapshot, record):
        identity, event = snapshot['intake_id'], record['event_digest']
        def action(cur):
            current = self._parent(cur, identity, 'INTAKE', locked=True)
            proof = record['proof']
            _require(_digest(event) and _digest(record['proof_hmac']) and type(proof) is dict,
                'sealed_voice_evidence_required')
            _require(proof.get('intake_id') == identity and proof.get('event_digest') == event
                and proof.get('revision') == current['revision'] == snapshot['revision']
                and proof.get('stage') == current['state']['stage'], 'voice_context_changed')
            cur.execute('SELECT raw_sha256 FROM nexus_v7_test.v8_intake_inbox '
                'WHERE intake_id=%s AND event_digest=%s FOR SHARE', (identity, event))
            _require(cur.fetchone() == (proof.get('raw_sha256'),), 'original_voice_bytes_required')
            cur.execute('SELECT proof_json,proof_hmac,created_at FROM nexus_v7_test.v8_intake_voice '
                'WHERE intake_id=%s AND event_digest=%s', (identity, event))
            old = cur.fetchone()
            if old:
                return dict(status='ALREADY_RECORDED' if old[:2] == (proof, record['proof_hmac'])
                    else 'CONFLICT', voice=dict(event_digest=event, proof=old[0], proof_hmac=old[1],
                        created_at=_iso(old[2]))), False
            cur.execute('INSERT INTO nexus_v7_test.v8_intake_voice '
                '(intake_id,event_digest,proof_json,proof_hmac) VALUES(%s,%s,%s::jsonb,%s) '
                'RETURNING created_at', (identity, event, _json(proof), record['proof_hmac']))
            return dict(status='RECORDED', voice=dict(record, created_at=_iso(cur.fetchone()[0]))), True
        return self.store._write(action)


class IntakeMediaCoordinator:
    def __init__(self, *, journal, audio_authority, transport, binding, app_secret, digest_key,
                 model_path=None, clock=utcnow, recognizer=None, voice_token=None):
        self.journal, self.audio, self.transport, self.binding = journal, audio_authority, transport, dict(binding)
        self.secret, self.key, self.model_path, self.clock = app_secret, digest_key, model_path, clock
        self.recognizer = recognizer
        self._voice_token = voice_token

    @staticmethod
    def _matches(snapshot, message, *, scope, purpose, stage, event_digest):
        """Bind both recovered and newly claimed receipts to the exact context."""
        try:
            context = media_context(snapshot, scope=scope, purpose=purpose, stage=stage,
                                    event_digest=event_digest)
            descriptor = message['descriptor']
            if scope == 'INTAKE':
                from .v8_intake_audio import validate_descriptor_for_snapshot
                validate_descriptor_for_snapshot(descriptor, snapshot, purpose=purpose)
            payload, deadline = audio_payload(snapshot, descriptor), audio_deadline(
                snapshot, descriptor, scope=scope, stage=stage)
            expires = message['expires_at']
            current_revision = (message['intake_revision'] == snapshot['revision'] if scope == 'INTAKE'
                                else 0 <= message['intake_revision'] <= snapshot['revision'])
            current_deadline = (_time(expires) == _time(deadline) if scope == 'INTAKE'
                                else _time(expires) <= _time(deadline))
            return (message['message_key'] == audio_key(snapshot, scope=scope, purpose=purpose,
                        stage=stage, event_digest=event_digest)
                and message['scope'] == scope and message['purpose'] == purpose and message['stage'] == stage
                and type(message['intake_revision']) is int and current_revision
                and message['context_sha256'] == context and message['payload'] == payload
                and descriptor.get('stage') == ('RETRY' if purpose == 'RETRY' else stage)
                and current_deadline
                and message['payload_sha256'] == audio_fingerprint(payload=payload, descriptor=descriptor,
                    context_sha256=context, scope=scope, purpose=purpose, stage=stage, expires_at=expires))
        except (_Denied, PermissionError, ValueError, KeyError, TypeError):
            return False

    def _deliver(self, snapshot, *, scope='INTAKE', purpose='PROMPT', stage=None, event_digest=None):
        from .v8_intake_audio import AudioUnavailable, APPROVED_NARRATION_REQUIRED
        from .v8_intake_voice_evidence import delivered_at
        from .v8_session_worker import SessionHalted
        identity = snapshot['intake_id' if scope == 'INTAKE' else 'session_id']
        stage = stage or snapshot['state']['stage']
        key = audio_key(snapshot, scope=scope, purpose=purpose, stage=stage, event_digest=event_digest)
        messages = self.journal.messages(identity, scope=scope)
        if any(m['state'] in ('ATTEMPTED', 'UNKNOWN', 'REJECTED') for m in messages):
            raise SessionHalted('AUDIO_ATTEMPT_REQUIRES_REVIEW')
        matches = [m for m in messages if m['message_key'] == key]
        if len(matches) > 1:
            raise SessionHalted('AUDIO_MESSAGE_AMBIGUOUS')
        if matches:
            message = matches[0]
        else:
            try:
                if scope == 'SESSION':
                    resolver = getattr(self.audio, 'resolve_session', None)
                    if not callable(resolver):
                        return APPROVED_NARRATION_REQUIRED
                    descriptor = resolver(snapshot, kind=stage.lower())
                else:
                    descriptor = self.audio.resolve(snapshot, purpose=purpose)
            except AudioUnavailable as error:
                if error.status == APPROVED_NARRATION_REQUIRED:
                    return error.status
                raise SessionHalted(error.status) from None
            result = self.journal.plan(snapshot, descriptor, scope=scope, purpose=purpose,
                stage=stage, event_digest=event_digest)
            if result.get('status') not in ('PLANNED', 'ALREADY_PLANNED'):
                raise SessionHalted('AUDIO_PLAN_NOT_ACKNOWLEDGED')
            message = result['message']
        if not self._matches(snapshot, message, scope=scope, purpose=purpose,
                             stage=stage, event_digest=event_digest):
            raise SessionHalted('AUDIO_PLAN_MISMATCH')
        if message['state'] == 'ACCEPTED':
            # Session and intake status packets share their authentic original
            # route. Only a delivered/read callback releases the image prompt.
            checked = self.clock()
            try:
                created, attempted, completed = (_time(message[field])
                    for field in ('created_at', 'attempted_at', 'completed_at'))
                if not created <= attempted <= completed <= checked:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise SessionHalted('AUDIO_RECEIPT_TIMING_INVALID') from None
            received = delivered_at(snapshot, self.journal.inbox(identity, scope=scope),
                message['provider_id'], app_secret=self.secret, digest_key=self.key, now=checked)
            return ('READY' if received is not None
                and received >= attempted.replace(microsecond=0) else 'WAIT_AUDIO_DELIVERY')
        if message['state'] != 'PLANNED':
            raise SessionHalted('AUDIO_ATTEMPT_REQUIRES_REVIEW')
        claim = self.journal.claim(snapshot, key, scope=scope, event_digest=event_digest)
        if claim.get('status') != 'CLAIMED':
            raise SessionHalted('AUDIO_CLAIM_NOT_ACKNOWLEDGED')
        current = self.journal.current(identity, scope=scope)
        message = claim['message']
        if (message.get('state') != 'ATTEMPTED'
                or not self._matches(current, message, scope=scope, purpose=purpose,
                    stage=stage, event_digest=event_digest)
                or self.clock() >= _time(message['expires_at'])):
            raise SessionHalted('AUDIO_CONTEXT_CHANGED_AFTER_CLAIM')
        outcome = self.transport.send_audio_once(message['payload'], snapshot=current,
            descriptor=message['descriptor'], scope=scope, purpose=purpose, stage=stage,
            context_sha256=message['context_sha256'], event_digest=event_digest)
        result = self.journal.finish(identity, key, scope=scope, outcome=outcome.state,
                                      provider_id=outcome.provider_id)
        if not recover_audio_ack(self.journal,identity,scope,claim,outcome,result):
            raise SessionHalted('AUDIO_SEND_REQUIRES_REVIEW')
        return 'WAIT_AUDIO_DELIVERY'

    def voice_pending_unclear(self, snapshot):
        from .v8_session_worker import SessionHalted
        if protocol_version(snapshot['state']) != 2:
            return []
        if any(message['state'] in ('ATTEMPTED', 'UNKNOWN', 'REJECTED')
               for message in self.journal.messages(snapshot['intake_id'], scope='INTAKE')):
            raise SessionHalted('AUDIO_ATTEMPT_REQUIRES_REVIEW')
        return self.journal.pending_unclear(snapshot)

    def before_prompt(self, snapshot):
        if protocol_version(snapshot['state']) != 2:
            return 'READY'
        if snapshot['state']['stage'] == 'MODE':
            return self._deliver(snapshot, purpose='OPENING')
        if audio_enabled(snapshot['state']):
            return self._deliver(snapshot)
        return 'READY'

    def before_session(self, snapshot, kind):
        if snapshot.get('audio_enabled') is not True or kind == 'professional_review':
            return 'READY'
        blocked = self.session_blocked(snapshot)
        if blocked is not None:
            return blocked
        return self._deliver(snapshot, scope='SESSION', stage=kind.upper())

    def session_blocked(self, snapshot):
        """Stop before input consumption when any earlier audio is uncertain."""
        if snapshot.get('audio_enabled') is not True:
            return None
        if any(message['state'] in ('ATTEMPTED', 'UNKNOWN', 'REJECTED')
               for message in self.journal.messages(snapshot['session_id'], scope='SESSION')):
            return 'AUDIO_ATTEMPT_REQUIRES_REVIEW'
        return None

    def prepare_voice(self, snapshot, row, messages):
        from .v8_intake_voice_evidence import authenticated_event, delivered_at, make_voice_proof
        from .v8_live_voice import MODEL_SHA256, answer_choice, download_voice, transcribe
        from .v8_session_worker import SessionHalted
        identity = snapshot['intake_id']
        old = self.journal.voice(identity, row['event_digest'])
        if old is not None:
            return old
        now = self.clock()
        event = authenticated_event(snapshot, row, app_secret=self.secret, digest_key=self.key, now=now)
        inbox = self.journal.inbox(identity)
        matches = [m for m in messages if m.get('state') == 'ACCEPTED'
            and m.get('intake_revision', m.get('revision')) == snapshot['revision']
            and m.get('stage') == snapshot['state']['stage']]
        if len(matches) != 1:
            raise PermissionError('One current voice prompt required')
        receipt = matches[0]
        received = delivered_at(snapshot, inbox, receipt['provider_id'],
            app_secret=self.secret, digest_key=self.key, now=now)
        descriptor = verify_voice_reply(event, receipt, snapshot, digest_key=self.key, now=now,
                                        delivered_at=received)
        choice, transcript = None, None
        stage = ('review_motive' if snapshot['state']['stage'] == 'FINAL_REVIEW'
                 else snapshot['state']['stage'].lower())
        try:
            if self.recognizer is not None:
                transcript = self.recognizer(event, stage=stage)
            else:
                if self.model_path is None:
                    raise SessionHalted('VOICE_MODEL_NOT_PREPARED')
                audio = download_voice(SimpleNamespace(media_id=descriptor['media_id'],
                    media_sha256=descriptor['media_sha256']), token=self._voice_token)
                transcript = transcribe(audio, model_path=self.model_path, stage=stage)
            # FINAL_REVIEW reuses only the exact Confirmar/Corrigir vocabulary.
            # The original snapshot and persisted proof retain FINAL_REVIEW.
            choice = answer_choice(stage, transcript) if type(transcript) is str else None
            if snapshot['state']['stage'].startswith('REVIEW_') or snapshot['state']['stage'] == 'FINAL_REVIEW':
                choice = {'1': 'CONFIRM', '2': 'CORRECT'}.get(choice)
            if choice is None:
                transcript = None
        except SessionHalted:
            raise
        except Exception:
            # Unclear content is recorded once and answered with the exact
            # approved retry recording; no raw audio or transcript is logged.
            choice, transcript = None, None
        record = make_voice_proof(snapshot, row, messages, inbox,
            app_secret=self.secret, digest_key=self.key, now=self.clock(), model_sha256=MODEL_SHA256,
            status='RECOGNIZED' if choice is not None else 'UNCLEAR', choice=choice, transcript=transcript)
        saved = self.journal.record_voice(snapshot, record)
        if saved.get('status') not in ('RECORDED', 'ALREADY_RECORDED'):
            raise SessionHalted('VOICE_PROOF_NOT_ACKNOWLEDGED')
        return saved['voice']

    def unclear_reply(self, snapshot, row, proof):
        if proof['proof']['status'] != 'UNCLEAR':
            return 'READY'
        return self._deliver(snapshot, purpose='RETRY', event_digest=row['event_digest'])
