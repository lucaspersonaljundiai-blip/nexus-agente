"""Explicit finite V7 prepare/run/stop commands. No operation on import.

The inherited V6 booking executor is used only after the persisted V7 intake.
Provider uncertainty stops the loop. Waiting polls never resend a message.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

from .v6_private_pilot_config import SoloPilotConfig
from .v6_private_pilot_runtime import V6PrivateSoloRuntime, owner_connection, WORKER
from .v6_private_credential_preflight import configuration
from .v6_write_enrollment_policy_once import enrollment_payload
from .v6_private_pilot_host import V6StepResult
from .v7_private_provision import provision_once
from .v7_pg_conversation import V7PgConversation
from .v7_private_question_sender import V7PrivateQuestionSender
from .v7_private_flow import V7PrivateFlow, briefing
from .v8_solo_medical_approval import approval_recorded, is_v8_run, record_approval, review_reference
from .v8_review_audio import narrate_mp3
from .v8_live_voice import prepare_recognizer
from .v8_private_resume import ResumeSource, V8PrivateResume, inspect_resume_source


def private_resume_source(env, *, run_id):
    """Optional exact descriptor; it cannot opt an ordinary V7 run into V8."""
    raw = env.get('NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON')
    approved = env.get('NEXUS_V8_PRIVATE_RESUME_APPROVED')
    if raw is None and approved is None:
        return None
    if (approved != 'YES' or type(raw) is not str or len(raw) > 512
            or not is_v8_run(run_id)):
        raise PermissionError('Exact private continuation approval required')
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate continuation field')
            result[key] = value
        return result
    document = json.loads(raw, object_pairs_hook=unique_fields)
    if type(document) is not dict or set(document) != {'run_id', 'revision', 'state_sha256'}:
        raise ValueError('Exact completed intake descriptor required')
    source = ResumeSource(**document)
    if source.run_id == run_id:
        raise PermissionError('A continuation must use a new run')
    return source


def _conversation(runtime):
    run_id = runtime.config.run_id
    skip_opening_audio = (
        is_v8_run(run_id) and runtime.env.get('NEXUS_V8_SKIP_OPENING_AUDIO_RUN') == run_id
    )
    return V7PgConversation(runtime.connect, run_id=run_id,
        clinic_id=runtime.binding['clinic_id'],sender_digest=runtime.sender_digest,
        digest_key=runtime.digest_key,current_authority=runtime.authority.current,enabled=True,
        skip_opening_audio=skip_opening_audio)


def build_flow(runtime, root):
    if type(runtime) is not V6PrivateSoloRuntime or not runtime.config.run_id.startswith('nia-v6-v7-'):
        raise PermissionError('New bound V7 runtime required')
    conversation = _conversation(runtime)
    source = private_resume_source(runtime.env, run_id=runtime.config.run_id)
    resumer = None
    if source is not None:
        if conversation.skip_opening_audio:
            raise PermissionError('Continuation requires a verified original opening')
        current = inspect_resume_source(runtime.connect, source_run_id=source.run_id,
            clinic_id=runtime.binding['clinic_id'], sender_digest=runtime.sender_digest,
            calendar_id=runtime.binding['calendar_id'],
            read_authority=runtime.authority.current)
        if current != source:
            raise PermissionError('Completed intake changed')
        with closing(runtime.connect()) as conn, conn.cursor() as cur:
            cur.execute('SELECT target_run_id FROM nexus_v7_test.intake_resumptions LIMIT 0')
        resumer = V8PrivateResume(runtime.connect, run_id=runtime.config.run_id,
            clinic_id=runtime.binding['clinic_id'], sender_digest=runtime.sender_digest,
            calendar_id=runtime.binding['calendar_id'],
            current_authority=runtime.authority.current, enabled=True)
    model_path = None
    if is_v8_run(runtime.config.run_id):
        with closing(runtime.connect()) as conn, conn.cursor() as cur:
            cur.execute('SELECT 1 FROM nexus_v7_test.medical_approvals LIMIT 0')
            cur.execute('SELECT delivery_state FROM nexus_v7_test.outbox LIMIT 0')
            cur.execute('SELECT v8_previous_selections FROM nexus_v6_test.offers LIMIT 0')
        narrate_mp3('Teste local da voz da NIA.')
        model_path = prepare_recognizer()
    wire = V7PrivateQuestionSender(runtime=runtime,root=root,model_path=model_path,enabled=True)
    # Complete the upload check before START or the first patient message.
    for asset in (wire.image, *wire.audios.values()):
        if conversation.skip_opening_audio and asset.kind == 'audio' and asset.stage == 'welcome':
            continue
        wire._media_id(asset)
    return V7PrivateFlow(runtime=runtime,conversation=conversation,wire=wire,
                         resume_source=source,resumer=resumer)


def drive(flow, *, sleep=time.sleep, emit=print):
    runtime = flow.runtime
    started = flow.start_once()
    if started in ('V8_RESUME_COMMIT_UNKNOWN_NO_RETRY', 'V8_RESUME_HELD_NO_RETRY'):
        return started
    if started != 'V7_STARTED':
        return 'V7_START_DENIED_NO_RETRY'
    last = None
    while runtime.clock() < runtime.config.closes_at:
        result = flow.tick_once()
        if type(result) is V6StepResult:
            if result.detail != 'ACCEPTED_BY_META':
                return 'V7_BOOKING_PHASE_HELD_NO_RETRY'
            result = 'V7_BOOKING_PHASE_ACCEPTED'
        if result != last:
            # Only fixed categorical results; no phone, token, answer or ID.
            emit(result,flush=True)
            last = result
        if result == 'V7_COMPLETE':
            return 'V7_COMPLETE_META_ACCEPTED'
        if result in ('WAITING_OR_HELD','WAITING_AUDIO_DELIVERY','V7_WAITING_SELECTION','V7_WAITING_CONFIRMATION',
                      'V8_WAITING_MEDICAL_APPROVAL','V8_WAITING_TEXT_FALLBACK'):
            # A reply may already have advanced the conversation since tick_once().
            if result == 'WAITING_OR_HELD' and flow.conversation.snapshot().stage in ('held', 'stopped', 'human'):
                return 'V7_INTAKE_HELD_NO_RETRY'
            sleep(2)
        # The last answer can commit between tick_once's snapshot and send_next.
        elif result not in ('ACCEPTED_BY_META','V7_BOOKING_PHASE_ACCEPTED','BOOKING_VERIFIED','READY','REVIEW_REPLACED',
                            'VOICE_ANSWER_COMMITTED','VOICE_REPROMPTED','VOICE_SUPERSEDED',
                            'VOICE_FALLBACK_COMMITTED','V8_WELCOME_ADVANCED'):
            return 'V7_PHASE_HELD_NO_RETRY'
    return 'V7_TEST_WINDOW_ENDED'


def _medical_review(runtime, args):
    if not is_v8_run(runtime.config.run_id) or runtime.authority.current() is not True:
        return 2
    offer = runtime.offers.current(runtime.config.offer_ref)
    if offer is None or offer.state != 'CONFIRMED':
        return 2
    conversation = _conversation(runtime)
    if conversation.auxiliary_state('approval_pending') != 'ACCEPTED':
        return 2
    if args == ['review']:
        slot = dict(offer.offer.options)[offer.selected_slot]
        print(json.dumps({'status': 'V8_MEDICAL_REVIEW', 'reference': review_reference(offer),
                          'briefing': briefing(conversation.snapshot()), 'slot': slot},
                         ensure_ascii=False), flush=True)
        return 0
    reference = args[1]
    if record_approval(lambda: owner_connection(runtime.env), offer, reference):
        print('V8_MEDICAL_APPROVAL_RECORDED', flush=True)
        return 0
    if reference == review_reference(offer) and approval_recorded(runtime.connect, offer):
        print('V8_MEDICAL_APPROVAL_ALREADY_RECORDED', flush=True)
        return 0
    return 2


def main(env=None,args=None):
    env = os.environ if env is None else env
    args = sys.argv[1:] if args is None else args
    review = args == ['review'] or len(args) == 2 and args[0] == 'approve'
    if (env.get('RENDER_SERVICE_ID')!=WORKER
            or env.get('NEXUS_V7_PRIVATE_PILOT_APPROVED')!='YES'
            or env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES'
            or not (review or args in (['prepare'],['run'],['stop']))):
        print('V7_PRIVATE_DRIVER_DISABLED'); return 2
    config=binding=revision=None
    try:
        raw=env['NEXUS_V6_PILOT_CONFIG_JSON']
        at=(datetime.fromisoformat(json.loads(raw)['opens_at']) if args==['stop']
            else datetime.now(timezone.utc))
        config=SoloPilotConfig.parse(raw,now=at)
        if not config.run_id.startswith('nia-v6-v7-'):
            raise PermissionError('V7 never reuses a V6 run')
        binding,_=configuration(env)
        if args==['prepare']:
            receipt={}
            result=provision_once(env,receipt=receipt)
            print(json.dumps({'status':result,**receipt}),flush=True)
            return 0 if result=='V7_PILOT_READY_COMMIT_ACK_NO_START' else 2
        text=env.get('NEXUS_V6_PILOT_APPROVED_POLICY_REVISION','')
        if text.isdigit() and int(text)>0: revision=int(text)
        if args==['stop']:
            result='V7_PRIVATE_STOP_REQUESTED'
        else:
            runtime=V6PrivateSoloRuntime(env)
            if review:
                return _medical_review(runtime, args)
            result=drive(build_flow(runtime,Path(__file__).resolve().parents[1]))
        print(result,flush=True)
        return 0 if result=='V7_COMPLETE_META_ACCEPTED' else 2
    except Exception:
        print('V7_PRIVATE_DRIVER_HELD_NO_RETRY',flush=True); return 2
    finally:
        if args in (['run'], ['stop']) and config is not None and binding is not None:
            print(stop_once(env,config,binding,policy_revision=revision),flush=True)


def stop_once(env,config,binding,*,policy_revision=None):
    """Contain independently of expired/revoked Google access; preserve unknowns."""
    if env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES' or env.get('RENDER_SERVICE_ID')!=WORKER:
        return 'V7_STOP_DISABLED'
    try:
        if not config.run_id.startswith('nia-v6-v7-'):
            return 'V7_STOP_FOREIGN_RUN_DENIED'
        locator,_=enrollment_payload(env)
        with closing(owner_connection(env)) as conn,conn,conn.cursor() as cur:
            cur.execute('SELECT opens_at,closes_at,authority_until,fence_state FROM nexus_v6_test.runs '
                'WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s FOR UPDATE',
                (config.run_id,binding['clinic_id'],binding['calendar_id']))
            row=cur.fetchone()
            if row is None:return 'V7_STOP_NO_BOUND_RUN'
            if row[:3]!=(config.opens_at,config.closes_at,config.authority_until):raise ValueError()
            cur.execute("UPDATE nexus_v6_test.runs SET fence_state='HOLD',relay_enabled=FALSE WHERE run_id=%s AND fence_state<>'CLOSED'",
                        (config.run_id,))
            if is_v8_run(config.run_id):
                cur.execute("UPDATE nexus_v7_test.conversations SET state_json=state_json-'voice_reply' "
                            "WHERE run_id=%s AND clinic_id=%s AND state_json->>'voice_reply' IS NOT NULL",
                            (config.run_id,binding['clinic_id']))
            cur.execute('SELECT revision,create_authorized FROM nexus_v6_google_write_policy_v1.policies WHERE binding_hash=%s FOR UPDATE',(locator,))
            policy=cur.fetchone()
            if policy is None:raise ValueError()
            if policy[1] is True:
                if policy_revision is None or policy[0]!=policy_revision:
                    return 'V7_RUN_HELD_POLICY_CHANGED_REVIEW'
                cur.execute('UPDATE nexus_v6_google_write_policy_v1.policies SET create_authorized=FALSE '
                    'WHERE binding_hash=%s AND revision=%s RETURNING revision',(locator,policy_revision))
                if cur.fetchone() is None:raise ValueError()
            cur.execute("SELECT to_regclass('nexus_v6_test.media_attempts')")
            media_table=cur.fetchone()
            if media_table!=(None,):
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts WHERE run_id=%s "
                    "AND state IN ('ATTEMPTED','UNKNOWN'))",(config.run_id,))
                if cur.fetchone()!=(False,):return 'V7_RUN_HELD_RECONCILIATION_REQUIRED'
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s AND state<>'CONFIRMED') "
                "OR EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE') "
                "OR EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN'))",
                (config.run_id,)*3)
            if cur.fetchone()!=(False,):return 'V7_RUN_HELD_RECONCILIATION_REQUIRED'
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN'))",(config.run_id,))
            if cur.fetchone()!=(False,):return 'V7_RUN_HELD_RECONCILIATION_REQUIRED'
            # Only known V6 and V7 provider outcomes may close this run.
            cur.execute("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=FALSE WHERE run_id=%s AND fence_state='HOLD'",
                        (config.run_id,))
        return 'V7_RUN_CLOSED_CREATE_DISABLED'
    except Exception:return 'V7_STOP_UNKNOWN_PRIVATE_REVIEW'


if __name__=='__main__':
    raise SystemExit(main())
