"""Transactional V7 inbox/state/outbox, bound to an existing isolated test run.

No DDL, credentials, HTTP route, booking or startup on import. Callers inject a
transactional private connection and current operator authority. ATTEMPTED is
never retried: a process crash or uncertain commit requires reconciliation.
"""
from contextlib import contextmanager, closing
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import re

from .v7_conversation import Conversation, Message, WELCOME, WELCOME_V8, pending, acknowledge, answer, stop, to_dict, from_dict, prompt_labels
from .v7_question_payload import SYSTEM_TEXT
from .v7_whatsapp_answer_intake import inspect_answer
from .v8_solo_medical_approval import is_v8_run
from nexus_integrado.nexus_adaptacao.integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)

_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_ID = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
AUXILIARY = {
    'lookup_text':(100000,'availability_lookup','text'),
    'lookup_audio':(100001,'availability_lookup','audio'),
    'slots_audio':(100002,'slot_choice','audio'),
    'summary_audio':(100003,'summary_confirmation','audio'),
    'confirmed_audio':(100004,'booking_confirmed','audio'),
    'end_text':(100005,'conversation_end','text'),
    'end_audio':(100006,'conversation_end','audio'),
    'approval_pending':(100007,'approval_pending','text'),
}


class V7PgConversation:
    def __init__(self, connect, *, run_id, clinic_id, sender_digest,
                 digest_key, current_authority, enabled=False):
        if (not callable(connect) or not callable(current_authority)
                or any(type(v) is not str or not _REF.fullmatch(v) for v in (run_id, clinic_id))
                or type(sender_digest) is not str or not _DIGEST.fullmatch(sender_digest)
                or type(digest_key) is not bytes or len(digest_key) < 32
                or type(enabled) is not bool):
            raise ValueError('Private V7 binding required')
        self.connect, self.binding = connect, (run_id, clinic_id, sender_digest)
        self.audio_first = is_v8_run(run_id)
        self.welcome = WELCOME_V8 if self.audio_first else WELCOME
        self.key, self.authority, self.enabled = digest_key, current_authority, enabled

    @contextmanager
    def _tx(self):
        conn = self.connect()
        with closing(conn):
            if conn.autocommit is not False:
                raise PermissionError('Transactional database required')
            with conn, conn.cursor() as cur:
                yield cur

    def _guard(self, cur):
        if not self.enabled or self.authority() is not True:
            raise PermissionError('V7 run unavailable')
        cur.execute('SELECT clinic_id, opens_at, closes_at, authority_until, '
                    'fence_state, relay_enabled, consent_current, calendar_exclusive, '
                    'clock_timestamp() FROM nexus_v6_test.locked_run_state(%s)',
                    (self.binding[0],))
        row = cur.fetchone()
        if not row:
            raise PermissionError('V7 run unavailable')
        clinic, opens, closes, authority, fence, relay, consent, exclusive, now = row
        if (clinic != self.binding[1] or fence != 'RUNNING'
                or relay is not True or consent is not True or exclusive is not True
                or any(type(t) is not datetime or t.tzinfo is None
                       for t in (opens, closes, authority, now))
                or not opens <= now < closes - timedelta(seconds=30) <= authority
                or closes > authority or closes - opens > timedelta(hours=1)
                or self.authority() is not True):
            raise PermissionError('V7 run unavailable')
        return now

    def _state(self, cur):
        cur.execute('SELECT state_json FROM nexus_v7_test.conversations '
                    'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s FOR UPDATE', self.binding)
        row = cur.fetchone()
        if row is None:
            raise PermissionError('V7 conversation not provisioned')
        return from_dict(row[0])

    def _payload_digest(self, message):
        fields = [message.stage, message.kind, message.revision, message.text]
        if message.choice_id is not None:
            fields.append(message.choice_id)
        value = json.dumps(fields, ensure_ascii=False, separators=(',', ':'))
        return hashlib.sha256(value.encode()).hexdigest()

    def _save(self, cur, state):
        cur.execute('UPDATE nexus_v7_test.conversations SET state_json=%s::jsonb, '
                    'updated_at=clock_timestamp() WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s',
                    (json.dumps(to_dict(state)), *self.binding))
        message = pending(state, welcome=self.welcome)
        if message is not None:
            cur.execute('INSERT INTO nexus_v7_test.outbox '
                        '(run_id,clinic_id,sender_digest,revision,stage,kind,payload_digest) '
                        'VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                        (*self.binding, message.revision, message.stage, message.kind,
                         self._payload_digest(message)))

    def provision_once(self, *, audio_enabled=True):
        if type(audio_enabled) is not bool:
            return 'DENIED'
        try:
            with self._tx() as cur:
                self._guard(cur)
                state = Conversation(audio_enabled=audio_enabled,
                                     phase='waiting' if self.audio_first else 'image')
                cur.execute('INSERT INTO nexus_v7_test.conversations '
                            '(run_id,clinic_id,sender_digest,state_json) VALUES (%s,%s,%s,%s::jsonb) '
                            'ON CONFLICT DO NOTHING RETURNING 1',
                            (*self.binding, json.dumps(to_dict(state))))
                if cur.fetchone() is None:
                    return 'ALREADY_PROVISIONED'
                self._save(cur, state)
            return 'PROVISIONED'
        except Exception:
            return 'NOT_COMMITTED'

    def snapshot(self):
        with self._tx() as cur:
            self._guard(cur)
            return self._state(cur)

    def send_next(self, *, send, media_permitted):
        """One bounded callback under the run fence, after an irrevocable claim.

        send(Message) returns (accepted/rejected/unknown, provider message ID).
        media_permitted(Message) must validate exact reviewed asset bytes and
        persisted preference before an image/audio claim; default host is off.
        Callback exceptions leave ATTEMPTED, blocking all automatic retries.
        """
        if not callable(send) or not callable(media_permitted):
            return 'DENIED'
        claimed = False
        try:
            with self._tx() as cur:
                now = self._guard(cur)
                state = self._state(cur)
                message = pending(state, welcome=self.welcome)
                if message is None:
                    return 'READY' if state.ready else 'WAITING_OR_HELD'
                if (self.audio_first and state.audio_enabled and message.kind == 'text'
                        and message.stage != 'mode'):
                    delivery = self._audio_delivery(cur, message.revision - 1, now)
                    if delivery != 'DELIVERED':
                        return delivery
                if message.kind != 'text' and media_permitted(message) is not True:
                    return 'MEDIA_NOT_VERIFIED'
                cur.execute("UPDATE nexus_v7_test.outbox SET state='ATTEMPTED',claimed_at=clock_timestamp() "
                            "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s "
                            "AND stage=%s AND kind=%s AND payload_digest=%s AND state='PREPARED' RETURNING 1",
                            (*self.binding, message.revision, message.stage, message.kind,
                             self._payload_digest(message)))
                if cur.fetchone() is None:
                    return 'ALREADY_ATTEMPTED_OR_DENIED'
            claimed = True
            # Separate transaction: claim has committed before possible I/O.
            # Run SHARE lock blocks STOP/revocation during the bounded callback.
            with self._tx() as cur:
                self._guard(cur)
                current = self._state(cur)
                current_message = pending(current, welcome=self.welcome)
                # A fast reply can add deferred_choice without changing output.
                if current_message != message:
                    return 'CLAIM_HELD_NO_SEND'
                if message.kind != 'text' and media_permitted(message) is not True:
                    return 'CLAIM_HELD_NO_SEND'
                outcome, provider_id = send(message)
                if (outcome not in ('accepted', 'rejected', 'unknown')
                        or outcome == 'accepted' and (
                            type(provider_id) is not str or not _ID.fullmatch(provider_id))
                        or outcome != 'accepted' and provider_id is not None):
                    raise ValueError('Invalid bounded transport receipt')
                cur.execute('UPDATE nexus_v7_test.outbox SET state=%s,provider_id=%s,completed_at=clock_timestamp() '
                            "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s AND state='ATTEMPTED' RETURNING 1",
                            (outcome.upper(), provider_id, *self.binding, message.revision))
                if cur.fetchone() != (1,):
                    raise ValueError('Receipt not committed')
                self._save(cur, acknowledge(current, revision=message.revision,
                    outcome=outcome, audio_first=self.audio_first))
            return 'ACCEPTED_BY_META' if outcome == 'accepted' else 'HELD_NO_RETRY'
        except Exception:
            # Commit of the claim itself can be unknown even if claimed=False.
            # Next invocation must inspect the durable row; never force retry.
            return 'UNKNOWN_NO_RETRY' if claimed else 'NOT_COMMITTED_OR_UNKNOWN'

    def receive(self, raw, signature, *, app_secret, phone_id, sender):
        """Verify inside the state lock; commit inbox, transition and outbox together."""
        try:
            expected = hmac.new(self.key, ('sender\0'+self.binding[1]+'\0'+sender).encode(),
                                hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, self.binding[2]):
                return 'DENIED'
            with self._tx() as cur:
                now = self._guard(cur)
                state = self._state(cur)
                route = inspect_signed_webhook(raw, signature, app_secret=app_secret,
                    clinic_phone_ids={self.binding[1]:phone_id})
                if route['item_count'] != 1:
                    return 'DENIED'
                payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
                entries = payload['entry']
                if len(entries) != 1 or len(entries[0]['changes']) != 1:
                    return 'DENIED'
                value = entries[0]['changes'][0]['value']
                if value.get('statuses') or len(value.get('messages', [])) != 1:
                    return 'DENIED'
                event = value['messages'][0]
                if (event.get('from') != sender or type(event.get('id')) is not str
                        or not _ID.fullmatch(event['id'])):
                    return 'DENIED'
                event_digest = hmac.new(self.key, ('event\0'+self.binding[1]+'\0'+event['id']).encode(),
                                        hashlib.sha256).hexdigest()
                if self.audio_first:
                    if state.greeting_digest == event_digest:
                        return 'GREETING_REPLAY'
                    if state.stage == 'welcome' and state.phase == 'waiting':
                        text = event.get('text', {}).get('body') if type(event.get('text')) is dict else None
                        timestamp = event.get('timestamp')
                        if (event.get('type') != 'text' or type(text) is not str
                                or text.strip().casefold().rstrip('!.') not in ('oi','olá','ola')
                                or type(timestamp) is not str or not re.fullmatch(r'[0-9]{1,12}',timestamp)):
                            return 'DENIED'
                        cur.execute('SELECT opens_at FROM nexus_v6_test.locked_run_state(%s)', (self.binding[0],))
                        opened = cur.fetchone()
                        if opened is None or not int(opened[0].timestamp()) <= int(timestamp) <= int(now.timestamp())+30:
                            return 'DENIED'
                        self._save(cur, replace(state, phase='image', revision=state.revision+1,
                                                greeting_digest=event_digest))
                        return 'GREETING_COMMITTED'
                cur.execute('SELECT clinic_id,sender_digest,prompt_revision,choice FROM nexus_v7_test.inbox '
                            'WHERE run_id=%s AND event_digest=%s', (self.binding[0], event_digest))
                old = cur.fetchone()
                prompt_revision = old[2] if old is not None else state.prompt_revision
                if prompt_revision is None or old is None and not prompt_labels(state.stage):
                    return 'NO_CURRENT_QUESTION'
                cur.execute('SELECT provider_id, floor(extract(epoch FROM claimed_at))::bigint,stage '
                            'FROM nexus_v7_test.outbox WHERE run_id=%s AND clinic_id=%s '
                            "AND sender_digest=%s AND revision=%s AND kind='text' AND state='ACCEPTED'",
                            (*self.binding, prompt_revision))
                row = cur.fetchone()
                if row is None or not prompt_labels(row[2]):
                    return 'DENIED'
                reply = inspect_answer(raw, signature, app_secret=app_secret, digest_key=self.key,
                    clinic_id=self.binding[1], phone_id=phone_id, sender=sender,
                    prompt_id=row[0], revision=prompt_revision,
                    choices=tuple(str(i+1) for i in range(len(prompt_labels(row[2])))),
                    prompt_sent_at=row[1], now=int(now.timestamp()), enabled=True,
                    conversation_ref=self.binding[0])
                if old is not None:
                    return ('ANSWER_REPLAY' if old == (self.binding[1], self.binding[2], reply.revision, reply.choice)
                            else 'DENIED')
                new = answer(state, prompt_revision=reply.revision, choice=reply.choice,
                             audio_first=self.audio_first)
                if new == state:
                    return 'DENIED'
                cur.execute('INSERT INTO nexus_v7_test.inbox '
                            '(run_id,clinic_id,sender_digest,event_digest,prompt_revision,choice) '
                            'VALUES (%s,%s,%s,%s,%s,%s)',
                            (*self.binding, reply.event_digest, reply.revision, reply.choice))
                self._save(cur, new)
            return 'ANSWER_COMMITTED'
        except Exception:
            return 'NOT_COMMITTED'

    def stop_once(self, *, human=False):
        try:
            with self._tx() as cur:
                # Local STOP only reduces this conversation. It may be recorded
                # after run expiry; it never changes protected run/Google grants.
                if not self.enabled or self.authority() is not True:
                    return 'DENIED'
                state = self._state(cur)
                if state.stage in ('stopped', 'human'):
                    return 'ALREADY_STOPPED'
                self._save(cur, stop(state, human=human))
            return 'STOPPED'
        except Exception:
            return 'NOT_COMMITTED'

    def auxiliary_state(self, phase):
        if phase not in AUXILIARY:
            return None
        return self.outbox_state(AUXILIARY[phase][0])

    def outbox_state(self, revision):
        with self._tx() as cur:
            self._guard(cur)
            cur.execute('SELECT state FROM nexus_v7_test.outbox WHERE '
                        'run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s',
                        (*self.binding,revision))
            row = cur.fetchone()
            return row[0] if row else None

    def _audio_delivery(self, cur, revision, now):
        cur.execute("SELECT delivery_state,completed_at FROM nexus_v7_test.outbox "
                    "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s "
                    "AND kind='audio' AND state='ACCEPTED'", (*self.binding, revision))
        row = cur.fetchone()
        if row is None:
            return 'AUDIO_DELIVERY_MISSING'
        delivery, completed = row
        if delivery in ('DELIVERED','READ'):
            return 'DELIVERED'
        if delivery == 'FAILED' or completed + timedelta(seconds=60) <= now:
            return 'AUDIO_DELIVERY_FAILED'
        return 'WAITING_AUDIO_DELIVERY'

    def auxiliary_audio_delivery(self, phase):
        return self.audio_delivery(AUXILIARY[phase][0])

    def audio_delivery(self, revision):
        with self._tx() as cur:
            now = self._guard(cur)
            return self._audio_delivery(cur, revision, now)

    def record_audio_delivery(self, statuses):
        """Persist signed, bound status updates after serializing with the send."""
        try:
            with self._tx() as cur:
                try:
                    self._guard(cur)
                except PermissionError:
                    return 'STATUS_IGNORED_NO_OPERATION'
                self._state(cur)
                for provider_id, status in statuses:
                    cur.execute("UPDATE nexus_v7_test.outbox SET delivery_state=%s "
                                "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s "
                                "AND provider_id=%s AND kind='audio' AND state='ACCEPTED' "
                                "AND coalesce(delivery_state,'') NOT IN ('DELIVERED','READ')",
                                (status, *self.binding, provider_id))
            return 'STATUS_COMMITTED'
        except Exception:
            return 'NOT_COMMITTED'

    def send_auxiliary(self, phase, *, send, media_permitted, current_phase_authority):
        """Trusted post-intake host only; exact phase facts rechecked under fence.

        Intake completion alone never authorizes confirmation/receipt audio.
        Caller must separately verify its paired text and booking phase.
        """
        if phase not in AUXILIARY:
            return 'DENIED'
        revision, stage, kind = AUXILIARY[phase]
        message = Message(stage,kind,revision,SYSTEM_TEXT.get(stage,'') if kind=='text' else '')
        return self._send_auxiliary(message, send=send, media_permitted=media_permitted,
                                    current_phase_authority=current_phase_authority)

    def send_slot_review(self, message, *, send, media_permitted, current_phase_authority):
        if (not self.audio_first or type(message) is not Message or message.stage != 'slot_review'
                or message.kind not in ('audio','text') or message.revision < 200000):
            return 'DENIED'
        return self._send_auxiliary(message, send=send, media_permitted=media_permitted,
                                    current_phase_authority=current_phase_authority)

    def _send_auxiliary(self, message, *, send, media_permitted, current_phase_authority):
        if not all(callable(callback) for callback in (send,media_permitted,current_phase_authority)):
            return 'DENIED'
        revision, stage, kind = message.revision, message.stage, message.kind
        claimed = False
        try:
            with self._tx() as cur:
                self._guard(cur)
                if not self._state(cur).ready or current_phase_authority() is not True:
                    return 'DENIED'
                if kind!='text' and media_permitted(message) is not True:
                    return 'MEDIA_NOT_VERIFIED'
                cur.execute('INSERT INTO nexus_v7_test.outbox '
                    '(run_id,clinic_id,sender_digest,revision,stage,kind,payload_digest) '
                    'VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (*self.binding,revision,stage,kind,self._payload_digest(message)))
                cur.execute("UPDATE nexus_v7_test.outbox SET state='ATTEMPTED',claimed_at=clock_timestamp() "
                    'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s '
                    "AND payload_digest=%s AND state='PREPARED' RETURNING 1",
                    (*self.binding,revision,self._payload_digest(message)))
                if cur.fetchone() is None:
                    return 'ALREADY_ATTEMPTED_OR_DENIED'
            claimed = True
            with self._tx() as cur:
                self._guard(cur)
                if not self._state(cur).ready or current_phase_authority() is not True:
                    if stage == 'slot_review':
                        cur.execute("UPDATE nexus_v7_test.outbox SET state='REJECTED',completed_at=clock_timestamp() "
                                    "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s "
                                    "AND state='ATTEMPTED'", (*self.binding,revision))
                        return 'REVIEW_REPLACED'
                    return 'CLAIM_HELD_NO_SEND'
                if kind!='text' and media_permitted(message) is not True:
                    return 'CLAIM_HELD_NO_SEND'
                outcome, provider_id = send(message)
                if (outcome not in ('accepted','rejected','unknown')
                        or outcome=='accepted' and (type(provider_id) is not str or not _ID.fullmatch(provider_id))
                        or outcome!='accepted' and provider_id is not None):
                    raise ValueError('Invalid receipt')
                cur.execute('UPDATE nexus_v7_test.outbox SET state=%s,provider_id=%s,completed_at=clock_timestamp() '
                    "WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND revision=%s AND state='ATTEMPTED' RETURNING 1",
                    (outcome.upper(),provider_id,*self.binding,revision))
                if cur.fetchone()!=(1,):
                    raise ValueError('Receipt not committed')
            return 'ACCEPTED_BY_META' if outcome=='accepted' else 'HELD_NO_RETRY'
        except Exception:
            return 'UNKNOWN_NO_RETRY' if claimed else 'NOT_COMMITTED_OR_UNKNOWN'
