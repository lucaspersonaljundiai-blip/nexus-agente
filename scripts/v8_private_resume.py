"""Private, one-time transfer of a completed V8 intake into a fresh run.

No START, DDL, provider request, environment lookup or I/O on import. The host
must provision a NEW run normally, call its ordinary START, then call
V8PrivateResume.provision_once instead of provisioning a welcome conversation.
The source stays CLOSED and untouched. A transferred intake cannot be used as
another source. Offers, approvals, provider IDs and greetings are never copied.

The injected authority must be the new runtime's current authority, not an
attestation saved from the old run. An uncertain COMMIT must be reconciled by
reading the provenance; it must not cause an automatic START or SEND retry.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import re

from .v7_conversation import Conversation, from_dict, to_dict


_RUN = re.compile(r'nia-v6-v7-v8-[a-z0-9][a-z0-9-]{0,59}\Z')
_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_CALENDAR = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.@-]{2,250}\Z')
_HASH = re.compile(r'[0-9a-f]{64}\Z')


class ResumeDenied(PermissionError):
    """A fixed category only; never include private state or connection data."""

    def __init__(self, code='resume_unavailable'):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ResumeSource:
    run_id: str
    revision: int
    state_sha256: str

    def __post_init__(self):
        if (type(self.run_id) is not str or not _RUN.fullmatch(self.run_id)
                or type(self.revision) is not int or self.revision <= 0
                or type(self.state_sha256) is not str
                or not _HASH.fullmatch(self.state_sha256)):
            raise ValueError('Exact completed intake descriptor required')


def _identity(run_id, clinic_id, sender_digest, calendar_id):
    if (type(run_id) is not str or not _RUN.fullmatch(run_id)
            or type(clinic_id) is not str or not _REF.fullmatch(clinic_id)
            or type(sender_digest) is not str or not _HASH.fullmatch(sender_digest)
            or type(calendar_id) is not str or not _CALENDAR.fullmatch(calendar_id)
            or calendar_id.lower() in ('primary', 'default', 'principal', 'personal')):
        raise ValueError('Exact isolated V8 binding required')


def _json_hash(document):
    raw = json.dumps(document, ensure_ascii=True, sort_keys=True,
                     separators=(',', ':')).encode('ascii')
    return hashlib.sha256(raw).hexdigest()


def _completed_state(document):
    try:
        state = from_dict(document)
    except Exception:
        raise ResumeDenied('source_state_invalid') from None
    if (state.stage != 'ready' or state.phase != 'text' or state.revision < 4
            or state.prompt_revision is not None or state.deferred_choice is not None
            or state.voice_reply is not None or state.voice_retry
            or not state.opening_audio_first or state.skip_opening_audio
            or state.greeting_digest is None):
        raise ResumeDenied('source_not_completed')
    answers = dict(state.answers)
    expected = ('motive', 'visit', 'exams')
    if answers.get('exams') == 'sim':
        expected += ('exam_kind',)
    if tuple(field for field, _ in state.answers) != expected:
        raise ResumeDenied('source_answers_incomplete')
    return state


def source_state_sha256(document):
    """Canonical hash of the complete, validated original persisted intake."""
    return _json_hash(to_dict(_completed_state(document)))


def resumed_conversation(document):
    """Preserve final answers/mode, but no inbound event or prior capability."""
    source = _completed_state(document)
    state = Conversation(stage='ready', phase='text', revision=0,
                         audio_enabled=source.audio_enabled, answers=source.answers,
                         opening_audio_first=True)
    return from_dict(to_dict(state))


def _require_transaction(conn):
    if getattr(conn, 'autocommit', None) is not False:
        raise ResumeDenied('transaction_required')


def _source_run(cur, run_id, *, locked):
    if locked:
        cur.execute('SELECT clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                    'fence_state,relay_enabled,consent_current,calendar_exclusive,checked_at '
                    'FROM nexus_v6_test.locked_run_state(%s)', (run_id,))
    else:
        cur.execute('SELECT clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                    'fence_state,relay_enabled,consent_current,calendar_exclusive,clock_timestamp() '
                    'FROM nexus_v6_test.runs WHERE run_id=%s', (run_id,))
    return cur.fetchone()


def _valid_times(row):
    return (row is not None and len(row) == 10
            and all(type(value) is datetime and value.tzinfo is not None
                    and value.utcoffset() is not None for value in (*row[2:5], row[9]))
            and row[2] < row[3] <= row[4])


def _source_clean(cur, binding):
    run_id = binding[0]
    # This first continuation supports a completed intake BEFORE any offer.
    # A selected/expired offer requires its own explicit continuation contract.
    cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s),'
                "EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE'),"
                'EXISTS(SELECT 1 FROM nexus_v6_test.offers WHERE run_id=%s),'
                "EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN')),"
                "EXISTS(SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN'))",
                (run_id,) * 5)
    if cur.fetchone() != (False,) * 5:
        raise ResumeDenied('source_effects_unavailable')
    cur.execute("SELECT to_regclass('nexus_v6_test.media_attempts')")
    if cur.fetchone() != (None,):
        cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts WHERE run_id=%s "
                    "AND state IN ('ATTEMPTED','UNKNOWN'))", (run_id,))
        if cur.fetchone() != (False,):
            raise ResumeDenied('source_media_uncertain')
    # Inspection is useful before the separately applied migration too.
    cur.execute("SELECT to_regclass('nexus_v7_test.intake_resumptions')")
    if cur.fetchone() != (None,):
        cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.intake_resumptions '
                    'WHERE target_run_id=%s)', (run_id,))
        if cur.fetchone() != (False,):
            raise ResumeDenied('source_is_resumption')


def _read_completed_source(cur, binding, calendar_id, *, row=None, locked=False):
    run_id, clinic_id, _ = binding
    row = _source_run(cur, run_id, locked=locked) if row is None else row
    if (not _valid_times(row) or row[:2] != (clinic_id, calendar_id)
            or row[9] < row[2]
            or row[5:9] != ('CLOSED', False, True, True)):
        raise ResumeDenied('source_run_unavailable')
    cur.execute('SELECT state_json FROM nexus_v7_test.conversations '
                'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s'
                + (' FOR UPDATE' if locked else ''), binding)
    record = cur.fetchone()
    if record is None:
        raise ResumeDenied('source_conversation_unavailable')
    state = _completed_state(record[0])
    _source_clean(cur, binding)
    cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s "
                "AND clinic_id=%s AND sender_digest=%s AND stage='welcome' AND kind='audio' "
                "AND state='ACCEPTED' AND delivery_state IN ('DELIVERED','READ'))", binding)
    if cur.fetchone() != (True,):
        raise ResumeDenied('source_opening_delivery_unverified')
    final_stage = 'review_' + state.answers[-1][0]
    cur.execute('SELECT o.stage,o.kind,o.state,EXISTS('
                'SELECT 1 FROM nexus_v7_test.inbox i WHERE i.run_id=o.run_id '
                'AND i.clinic_id=o.clinic_id AND i.sender_digest=o.sender_digest '
                "AND i.prompt_revision=o.revision AND i.choice='1') "
                'FROM nexus_v7_test.outbox o WHERE o.run_id=%s AND o.clinic_id=%s '
                'AND o.sender_digest=%s AND o.revision=%s', (*binding, state.revision - 2))
    review = cur.fetchone()
    if (review is None or review[:3] != (final_stage, 'text', 'ACCEPTED')
            or review[3] is not True):
        # The original voice resolver does not persist the resolved prompt
        # alongside last_voice_digest. That field alone cannot prove that the
        # FINAL review was confirmed. Preserve either mode when its final
        # authenticated inbox confirmation exists; otherwise fail closed.
        raise ResumeDenied('source_final_confirmation_unverified')
    return state


def inspect_resume_source(connect, *, source_run_id, clinic_id, sender_digest,
                          calendar_id, read_authority):
    """Read a reviewable descriptor; do not start/alter either run or policy."""
    _identity(source_run_id, clinic_id, sender_digest, calendar_id)
    if not callable(connect) or not callable(read_authority):
        raise ValueError('Private source reader required')
    try:
        if read_authority() is not True:
            raise ResumeDenied('source_read_not_authorized')
        with closing(connect()) as conn:
            _require_transaction(conn)
            with conn, conn.cursor() as cur:
                cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                state = _read_completed_source(cur, (source_run_id, clinic_id, sender_digest),
                                               calendar_id)
                cur.execute("SELECT to_regclass('nexus_v7_test.intake_resumptions')")
                if cur.fetchone() != (None,):
                    cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.intake_resumptions '
                                'WHERE source_run_id=%s AND clinic_id=%s AND sender_digest=%s)',
                                (source_run_id, clinic_id, sender_digest))
                    if cur.fetchone() != (False,):
                        raise ResumeDenied('source_already_transferred')
                if read_authority() is not True:
                    raise ResumeDenied('source_read_not_authorized')
                return ResumeSource(source_run_id, state.revision,
                                    source_state_sha256(to_dict(state)))
    except ResumeDenied:
        raise
    except Exception:
        raise ResumeDenied('source_read_unavailable') from None


class V8PrivateResume:
    def __init__(self, connect, *, run_id, clinic_id, sender_digest, calendar_id,
                 current_authority, enabled=False):
        _identity(run_id, clinic_id, sender_digest, calendar_id)
        if (not callable(connect) or not callable(current_authority)
                or type(enabled) is not bool):
            raise ValueError('Private continuation authority required')
        self.connect = connect
        self.binding = (run_id, clinic_id, sender_digest)
        self.calendar_id = calendar_id
        self.authority = current_authority
        self.enabled = enabled

    def _target_guard(self, row, *, now=None):
        now = row[9] if now is None and row is not None else now
        if (not _valid_times(row) or row[:2] != (self.binding[1], self.calendar_id)
                or row[5:9] != ('RUNNING', True, True, True)
                or not row[2] <= now < row[3] - timedelta(minutes=6)
                or row[3] - row[2] > timedelta(minutes=20)):
            raise ResumeDenied('new_run_unavailable')

    def provision_once(self, source):
        """Atomically create ready intake + provenance; never mutate the source.

        PROVISIONED: committed. ALREADY_RESUMED: exact prior transfer found,
        no mutation. DENIED/NOT_COMMITTED: no committed transfer by this call.
        RESUME_COMMIT_UNKNOWN_NO_RETRY: acknowledgement is uncertain; READ first.
        """
        if type(source) is not ResumeSource or source.run_id == self.binding[0]:
            return 'DENIED'
        conn = None
        commit_started = False
        try:
            if not self.enabled or self.authority() is not True:
                raise ResumeDenied('resume_not_authorized')
            conn = self.connect()
            _require_transaction(conn)
            with conn.cursor() as cur:
                # Consistent order avoids reciprocal lock acquisition. Run
                # locks are provided by the existing narrow protected reader.
                rows = {run_id: _source_run(cur, run_id, locked=True)
                        for run_id in sorted((source.run_id, self.binding[0]))}
                target = rows[self.binding[0]]
                self._target_guard(target)
                if self.authority() is not True:
                    raise ResumeDenied('resume_not_authorized')
                source_binding = (source.run_id, *self.binding[1:])
                state = _read_completed_source(cur, source_binding, self.calendar_id,
                                               row=rows[source.run_id], locked=True)
                if (state.revision != source.revision or not hmac.compare_digest(
                        source_state_sha256(to_dict(state)), source.state_sha256)):
                    raise ResumeDenied('source_changed')
                cur.execute('SELECT target_run_id,source_run_id,clinic_id,sender_digest,'
                            'calendar_id,source_revision,source_state_sha256 '
                            'FROM nexus_v7_test.intake_resumptions '
                            'WHERE target_run_id=%s OR (source_run_id=%s AND clinic_id=%s '
                            'AND sender_digest=%s)', (*self.binding[:1], *source_binding))
                existing = cur.fetchall()
                expected = (self.binding[0], source.run_id, *self.binding[1:],
                            self.calendar_id, source.revision, source.state_sha256)
                if existing:
                    if existing == [expected]:
                        conn.rollback()
                        return 'ALREADY_RESUMED'
                    raise ResumeDenied('source_or_target_already_used')
                cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.conversations WHERE run_id=%s),'
                            'EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s),'
                            'EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s),'
                            'EXISTS(SELECT 1 FROM nexus_v6_test.offers WHERE run_id=%s),'
                            'EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s)',
                            (self.binding[0],) * 5)
                if cur.fetchone() != (False,) * 5:
                    raise ResumeDenied('new_run_not_empty')
                resumed = to_dict(resumed_conversation(to_dict(state)))
                cur.execute('INSERT INTO nexus_v7_test.conversations '
                            '(run_id,clinic_id,sender_digest,state_json) VALUES(%s,%s,%s,%s::jsonb)',
                            (*self.binding, json.dumps(resumed, ensure_ascii=True, separators=(',', ':'))))
                cur.execute('INSERT INTO nexus_v7_test.intake_resumptions '
                            '(target_run_id,source_run_id,clinic_id,sender_digest,calendar_id,'
                            'source_revision,source_state_sha256,target_state_sha256) '
                            'VALUES(%s,%s,%s,%s,%s,%s,%s,%s)', (*expected, _json_hash(resumed)))
                cur.execute('SELECT clock_timestamp()')
                self._target_guard(target, now=cur.fetchone()[0])
                if self.authority() is not True:
                    raise ResumeDenied('resume_not_authorized')
            commit_started = True
            conn.commit()
            return 'PROVISIONED'
        except ResumeDenied:
            if conn is not None and not commit_started:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return 'DENIED'
        except Exception:
            if conn is not None and not commit_started:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return 'RESUME_COMMIT_UNKNOWN_NO_RETRY' if commit_started else 'NOT_COMMITTED'
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
