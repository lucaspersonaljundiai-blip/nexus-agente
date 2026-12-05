"""ONE private V8 continuation attempt; REVIEW BEFORE USE, inert on import.

Run the parent from the deployed aaf81d6 checkout on the existing worker.
Required process flags (never written into Render configuration here):
    NEXUS_V6_PRIVATE_PILOT_APPROVED=YES
    NEXUS_V7_PRIVATE_PILOT_APPROVED=YES
    NEXUS_V8_PRIVATE_RESUME_APPROVED=YES
    NEXUS_V8_RECEIVER_BOUND_RUN=nia-v6-v7-v8-20261119162211
The receiver marker records the operator's separate verification of the new
live receiver binding; this helper does not perform or replace that check.

Parent: getpass the ORIGINAL receiver binding and explicit service_id, verify
the exact eligible source, reserve the private attempt directory, and Popen
this same file with --run once. No opens_at exists in the parent. The child
receives the two private inputs only in its environment and never prompts.

Child: claim its local attempt once, warm the voice/model in THIS process,
recheck source, Meta line, all 12 media assets, and Google access/metadata.
Only then create the 20/25-minute config, invoke original provision_once once,
and invoke driver.main(env, ['run']) once IN THIS PROCESS. The driver owns
START, atomic source transfer, sends and its finally/STOP. No direct START,
resume call, synthetic greeting, professional approval, refresh or retry.

R2 reconciles the empty, owned predecessor directory and unused database run
before Popen. It normalizes ONLY its newly created directory from inherited
02700 to exact 0700, preserving the strict directory validator below.
The predecessor path is inspected read-only and never changed or removed.

Artifacts: /tmp/nexus-v8-resume-20261119162211-r2, directory 0700/files 0600.
Creation is exclusive, symlinks rejected, JSON writes and directory fsynced.
Artifacts never contain tokens, keys or DSNs. Never remove evidence to retry.
PID is not START, transfer, receipt, delivery, or survival of the container.
Unknown PREPARE/launch/transfer outcomes require read-only reconciliation.
"""

import base64
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from types import SimpleNamespace
import warnings


RUN_ID = 'nia-v6-v7-v8-20261119162211'
OFFER_REF = 'v8-offer-20261119162211'
SLOT_PREFIX = 'v8-slot-20261119162211-'
BASELINE_COMMIT = 'aaf81d6a85f085b5db6744b052ea10502c828f4b'
ARTIFACT_DIR = Path('/tmp/nexus-v8-resume-20261119162211-r2')
PREDECESSOR_DIR = Path('/tmp/nexus-v8-resume-20261119162211')
SOURCE = {
    'run_id': 'nia-v6-v7-v8-20261119123938',
    'revision': 21,
    'state_sha256': 'ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9',
}
SOURCE_OFFER_REF = 'v8-offer-20261119123938'
RECIPIENT = '5511995814886'
PREPARED = 'V7_PILOT_READY_COMMIT_ACK_NO_START'
SAFE_STATUS = re.compile(r'[A-Z][A-Z0-9_]{0,127}\Z')
IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z')
INPUT_BINDING = 'NEXUS_V8_LAUNCH_OLD_BINDING_JSON'
INPUT_SERVICE = 'NEXUS_V8_LAUNCH_SERVICE_ID'
INPUT_HELPER_SHA = 'NEXUS_V8_LAUNCH_HELPER_SHA256'


class Held(Exception):
    """Fixed categorical reason only; never include private input/errors."""


def require(condition, reason):
    if condition is not True:
        raise Held(reason)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'V8_DUPLICATE_JSON_FIELD')
    return result


def compact(document):
    return json.dumps(document, ensure_ascii=True, separators=(',', ':'))


def now():
    return datetime.now(timezone.utc)


def private_input(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return getpass.getpass(prompt)


def verify_checkout(root, env):
    observed = env.get('RENDER_GIT_COMMIT')
    source = 'RENDER_GIT_COMMIT'
    if not observed:
        checked = subprocess.run(['git', 'rev-parse', '--verify', 'HEAD'],
            cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=5, check=False)
        require(checked.returncode == 0, 'V8_BASELINE_REVISION_UNAVAILABLE')
        observed = checked.stdout.decode('ascii').strip()
        source = 'git_rev_parse_HEAD'
    require(observed == BASELINE_COMMIT, 'V8_PUBLISHED_BASELINE_REVISION_MISMATCH')
    return {'source': source, 'commit': observed}


def dependencies(root):
    require((root / 'scripts/v7_private_driver.py').is_file(),
            'V8_BASELINE_REPOSITORY_CWD_REQUIRED')
    sys.path.insert(0, str(root))
    from scripts.v6_private_credential_preflight import configuration
    from scripts.v6_private_pilot_config import SoloPilotConfig
    from scripts.v6_private_pilot_runtime import WORKER
    from scripts.v6_exclusive_meta_line import PHONE, V6ExclusiveMetaLine
    from scripts.v7_private_provision import provision_once, verify_calendar_metadata
    from scripts import v7_private_driver as driver
    from scripts.v8_private_resume import ResumeSource, inspect_resume_source
    from scripts.v7_reviewed_media import load_audio_release
    from scripts.v6_welcome_assets import load_welcome_assets
    from scripts.v7_private_media_upload import IMAGE_SHA
    from scripts.v8_review_audio import narrate_mp3
    from scripts.v8_live_voice import prepare_recognizer
    from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
    from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
    from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
    from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
    from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
    from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
    return SimpleNamespace(**locals())


def operator_read_allowed(env, deps):
    # This local operator attestation authorizes only the source READ. The
    # original driver injects real current runtime authority for the transfer.
    return (env.get('RENDER_SERVICE_ID') == deps.WORKER
            and env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED') == 'YES'
            and env.get('NEXUS_V7_PRIVATE_PILOT_APPROVED') == 'YES'
            and env.get('NEXUS_V8_PRIVATE_RESUME_APPROVED') == 'YES'
            and env.get('NEXUS_V8_RECEIVER_BOUND_RUN') == RUN_ID)


def configure_private_flags(env, deps):
    require(operator_read_allowed(env, deps), 'V8_PRIVATE_WORKER_RECEIVER_AUTHORITY_REQUIRED')
    # Set the approved values explicitly in the per-process copy only.
    for name in ('NEXUS_V6_PRIVATE_PILOT_APPROVED', 'NEXUS_V7_PRIVATE_PILOT_APPROVED',
                 'NEXUS_V8_PRIVATE_RESUME_APPROVED'):
        env[name] = 'YES'
    env['NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON'] = compact(SOURCE)
    env.pop('NEXUS_V8_SKIP_OPENING_AUDIO_RUN', None)
    env.pop('NEXUS_V6_PILOT_APPROVED_POLICY_REVISION', None)
    require(deps.driver.private_resume_source(env, run_id=RUN_ID) == deps.ResumeSource(**SOURCE),
            'V8_EXACT_SOURCE_DESCRIPTOR_REQUIRED')


def validate_inputs(raw, service_id, env, deps):
    require(type(raw) is str and 0 < len(raw) <= 8192, 'V8_OLD_BINDING_UNAVAILABLE')
    old = json.loads(raw, object_pairs_hook=unique)
    require(type(old) is dict and set(old) == {
        'run_id', 'clinic_id', 'sender', 'phone_id', 'offer_ref'}, 'V8_OLD_BINDING_SHAPE_DENIED')
    require(all(type(value) is str and 1 <= len(value) <= 128
                and all(33 <= ord(char) <= 126 for char in value)
                for value in old.values()), 'V8_OLD_BINDING_VALUE_DENIED')
    require(old['run_id'] == SOURCE['run_id'] and old['offer_ref'] == SOURCE_OFFER_REF
            and old['phone_id'] == deps.PHONE and old['sender'] == RECIPIENT,
            'V8_OLD_BINDING_IDENTITY_DENIED')
    require(type(service_id) is str and IDENTIFIER.fullmatch(service_id) is not None,
            'V8_EXPLICIT_SERVICE_ID_REQUIRED')
    enrollment, _ = deps.configuration(env)
    require(old['clinic_id'] == enrollment['clinic_id'], 'V8_OLD_CLINIC_BINDING_MISMATCH')
    previous = env.get('NEXUS_V6_PILOT_CONFIG_JSON')
    if previous:
        data = json.loads(previous, object_pairs_hook=unique)
        previous_config = deps.SoloPilotConfig.parse(previous,
            now=datetime.fromisoformat(data['opens_at']))
        require(previous_config.ingress_binding(enrollment['clinic_id']) == old,
                'V8_PREVIOUS_CONFIG_BINDING_MISMATCH')
        require(previous_config.service_id == service_id, 'V8_PREVIOUS_SERVICE_ID_MISMATCH')
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    require(len(key) == 32, 'V8_PRIVATE_DIGEST_KEY_UNAVAILABLE')
    sender_digest = hmac.new(key,
        ('sender\0' + old['clinic_id'] + '\0' + old['sender']).encode(), hashlib.sha256).hexdigest()
    return old, enrollment, sender_digest


def read_source(env, deps, enrollment, sender_digest):
    descriptor = deps.inspect_resume_source(
        lambda: deps.connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL']),
        source_run_id=SOURCE['run_id'], clinic_id=enrollment['clinic_id'],
        sender_digest=sender_digest, calendar_id=enrollment['calendar_id'],
        read_authority=lambda: operator_read_allowed(env, deps))
    require(descriptor == deps.ResumeSource(**SOURCE), 'V8_SOURCE_CHANGED_OR_CONSUMED')
    return descriptor



def reconcile_predecessor(env, deps, enrollment, sender_digest):
    fd = os.open(PREDECESSOR_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.getuid() == os.geteuid()
                and stat.S_IMODE(meta.st_mode) == 0o2700,
                'V8_PREDECESSOR_DIRECTORY_RECONCILIATION_DENIED')
        require(os.listdir(fd) == [], 'V8_PREDECESSOR_NOT_EMPTY_REVIEW_REQUIRED')
    finally:
        os.close(fd)
    with closing(deps.connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL'])) as conn:
        with conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE run_id=%s)', (RUN_ID,))
            require(cur.fetchone() == (False,), 'V8_NEW_RUN_ALREADY_EXISTS_NO_RETRY')
    read_source(env, deps, enrollment, sender_digest)
    return {'path': str(PREDECESSOR_DIR), 'mode': '0o2700', 'owned_directory': True,
            'empty': True, 'new_run_absent': True, 'source_eligible': True,
            'checked_at': now().isoformat(), 'predecessor_modified': False}


def normalize_new_directory():
    # Only the newly/exclusively created R2 path may lose an inherited SGID bit.
    # No permissions are added; any other mode/owner/type remains denied.
    fd = os.open(ARTIFACT_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.getuid() == os.geteuid()
                and stat.S_IMODE(meta.st_mode) in (stat.S_IRWXU, stat.S_IRWXU | stat.S_ISGID),
                'V8_NEW_DIRECTORY_NORMALIZATION_DENIED')
        os.fchmod(fd, stat.S_IRWXU)
        require(stat.S_IMODE(os.fstat(fd).st_mode) == stat.S_IRWXU,
                'V8_NEW_DIRECTORY_NORMALIZATION_UNVERIFIED')
        os.fsync(fd)
    finally:
        os.close(fd)


def directory_fd():
    fd = os.open(ARTIFACT_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    meta = os.fstat(fd)
    if not (stat.S_ISDIR(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o700
            and meta.st_uid == os.getuid()):
        os.close(fd)
        raise Held('V8_PRIVATE_ATTEMPT_DIRECTORY_DENIED')
    return fd


def private_json(name, document):
    require(re.fullmatch(r'[a-z][a-z0-9-]*\.json', name) is not None,
            'V8_PRIVATE_ARTIFACT_NAME_DENIED')
    directory = directory_fd()
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write(compact(document) + '\n')
            output.flush()
            os.fsync(output.fileno())
        os.fsync(directory)
    finally:
        os.close(directory)


def read_private_json(name):
    directory = directory_fd()
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            meta = os.fstat(source.fileno())
            require(stat.S_ISREG(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o600
                    and meta.st_uid == os.getuid() and meta.st_size <= 16384,
                    'V8_PRIVATE_ARTIFACT_READ_DENIED')
            raw = source.read(16385)
        require(len(raw) <= 16384, 'V8_PRIVATE_ARTIFACT_READ_DENIED')
        return json.loads(raw, object_pairs_hook=unique)
    finally:
        os.close(directory)


def safe_reason(error, phase):
    reason = error.args[0] if type(error) is Held and len(error.args) == 1 else phase
    return reason if type(reason) is str and SAFE_STATUS.fullmatch(reason) else 'V8_PRIVATE_HELD_NO_RETRY'


def planned_binding(old):
    return dict(run_id=RUN_ID, clinic_id=old['clinic_id'], sender=old['sender'],
                phone_id=old['phone_id'], offer_ref=OFFER_REF)


def parent_main():
    phase = 'V8_RESUME_PARENT_PREFLIGHT_HELD_NO_RETRY'
    try:
        require(sys.stdin.isatty(), 'V8_PRIVATE_TTY_REQUIRED')
        root = Path.cwd().resolve(strict=True)
        env = dict(os.environ)
        baseline = verify_checkout(root, env)
        deps = dependencies(root)
        configure_private_flags(env, deps)
        raw = private_input('Binding ORIGINAL da origem encerrada, JSON privado: ')
        service_id = private_input('service_id (obrigatorio, privado): ')
        old, enrollment, digest = validate_inputs(raw, service_id, env, deps)
        predecessor = reconcile_predecessor(env, deps, enrollment, digest)
        helper = Path(__file__).absolute()
        require(not helper.is_symlink() and helper.is_file(), 'V8_HELPER_PATH_DENIED')
        helper = helper.resolve(strict=True)
        helper_sha = hashlib.sha256(helper.read_bytes()).hexdigest()
        os.umask(0o077)
        require(not ARTIFACT_DIR.exists() and not ARTIFACT_DIR.is_symlink(),
                'V8_LOCAL_ATTEMPT_ALREADY_EXISTS_NO_RETRY')
        ARTIFACT_DIR.mkdir(mode=0o700, parents=False, exist_ok=False)
        normalize_new_directory()
        private_json('launch-attempt.json', {
            'run_id': RUN_ID, 'offer_ref': OFFER_REF, 'source': SOURCE,
            'baseline': baseline, 'helper_sha256': helper_sha,
            'predecessor_reconciliation': predecessor,
            'receiver_bound_run': RUN_ID, 'window_created': False,
            'attempted_at': now().isoformat(), 'automatic_retry': False})
        private_json('receiver-binding.json', planned_binding(old))
        env[INPUT_BINDING], env[INPUT_SERVICE] = compact(old), service_id
        env[INPUT_HELPER_SHA] = helper_sha
        directory = directory_fd()
        try:
            log_fd = os.open('runner.log', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
            os.fsync(directory)
        finally:
            os.close(directory)
        with os.fdopen(log_fd, 'ab', buffering=0) as log:
            phase = 'V8_RESUME_LAUNCH_OUTCOME_UNKNOWN_NO_RETRY'
            process = subprocess.Popen([sys.executable, '-u', str(helper), '--run'],
                cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        private_json('launch.json', {'pid': process.pid, 'run_id': RUN_ID,
            'operational_readiness_verified': False, 'automatic_retry': False})
        print('V8_RESUME_CHILD_LAUNCHED_VERIFY_PROCESS_AND_DATABASE', flush=True)
        return 0
    except (Exception, KeyboardInterrupt) as error:
        print(safe_reason(error, phase), flush=True)
        return 2


def verify_media(root, env, deps):
    audios = deps.load_audio_release(root, v8=True)
    image, _ = deps.load_welcome_assets(root)
    assets = [(deps.IMAGE_SHA, image.data)] + [(item.sha256, item.data) for item in audios.values()]
    require(len(assets) == 12, 'V8_EXACT_MEDIA_SET_REQUIRED')
    with closing(deps.connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL'])) as conn:
        with conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            cur.execute('SELECT target_run_id FROM nexus_v7_test.intake_resumptions LIMIT 0')
            cur.execute('SELECT 1 FROM nexus_v7_test.medical_approvals LIMIT 0')
            cur.execute('SELECT delivery_state FROM nexus_v7_test.outbox LIMIT 0')
            cur.execute('SELECT v8_previous_selections FROM nexus_v6_test.offers LIMIT 0')
            for digest, data in assets:
                require(hashlib.sha256(data).hexdigest() == digest, 'V8_REVIEWED_MEDIA_BYTES_MISMATCH')
                cur.execute('SELECT media_id FROM nexus_v7_test.media_assets '
                    "WHERE phone_id=%s AND asset_sha256=%s AND asset_size=%s AND state='READY' "
                    "AND updated_at>clock_timestamp()-interval '29 days'", (deps.PHONE, digest, len(data)))
                row = cur.fetchone()
                require(row is not None and type(row[0]) is str
                        and re.fullmatch(r'[0-9]{5,40}', row[0]) is not None,
                        'V8_REVIEWED_MEDIA_NOT_READY')
    return len(assets)


def candidates(at):
    earliest = at + timedelta(minutes=60)
    first = earliest.replace(minute=(earliest.minute // 30) * 30, second=0, microsecond=0)
    if first < earliest:
        first += timedelta(minutes=30)
    return [dict(slot_id=SLOT_PREFIX + str(index + 1),
                 start=(first + timedelta(minutes=30 * index)).isoformat(),
                 end=(first + timedelta(minutes=30 * (index + 1))).isoformat()) for index in range(3)]


def verify_google(env, deps, enrollment):
    bound, (key, index) = deps.configuration(env)
    require(bound == enrollment, 'V8_ENROLLMENT_CHANGED')
    connect = lambda: deps.connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL'])
    cipher = deps.EnvelopeCipher(deps._KeyProvider(key))
    kwargs = dict(index_key=index, clock=now, storage_profile='v6-isolated-v1')
    vault = deps.PostgresWriteCredentialVault(connect, cipher, **kwargs)
    policies = deps.PostgresWritePolicyRepository(connect, cipher, **kwargs)
    fields = {name: enrollment[name] for name in ('operator_id', 'clinic_id', 'calendar_id', 'google_account')}
    scoped = fields | {name: enrollment[name] for name in ('professional_id', 'unit_id')}
    deadline = now() + timedelta(seconds=30)
    credential = vault._load_access_binding(fields, deadline)
    cancel = policies._load_binding(scoped, deadline, include_cancel=True)
    reschedule = policies._load_binding(scoped, deadline, include_reschedule=True)
    require(cancel.cancel_authorized is False and reschedule.reschedule_authorized is False
            and replace(cancel, cancel_authorized=False) == replace(reschedule, reschedule_authorized=False),
            'V8_GOOGLE_POLICY_SNAPSHOT_MISMATCH')
    require(cancel.write_enrollment_authorized is True and cancel.clinic_write_consented is True
            and cancel.create_authorized is False and cancel.refresh_authorized is False
            and cancel.paused is False and cancel.revoked is False
            and cancel.credential_ref == credential.credential_ref
            and credential.granted_scopes == deps.WRITE_SCOPES,
            'V8_GOOGLE_PREPARE_POLICY_UNAVAILABLE')
    preview = candidates(now())
    metadata = SimpleNamespace(start=datetime.fromisoformat(preview[0]['start']),
        end=datetime.fromisoformat(preview[-1]['end']), calendar_summary='NEXUS — Testes')
    require(deps.verify_calendar_metadata(enrollment, metadata, credential) is True,
            'V8_GOOGLE_CALENDAR_METADATA_UNAVAILABLE')
    checked = now()
    require(checked + timedelta(minutes=27) < credential.expires_at
            and checked + timedelta(minutes=25) <= cancel.valid_until,
            'V8_GOOGLE_AUTHORITY_WINDOW_TOO_SHORT')
    return credential.expires_at, cancel.valid_until


def child_main():
    env = deps = config = enrollment = None
    revision = None
    prepared = driver_called = False
    phase = 'V8_RESUME_CHILD_PREFLIGHT_HELD_NO_RETRY'
    try:
        root = Path.cwd().resolve(strict=True)
        env = dict(os.environ)
        baseline = verify_checkout(root, env)
        deps = dependencies(root)
        configure_private_flags(env, deps)
        helper = Path(__file__).absolute()
        require(not helper.is_symlink() and helper.is_file(), 'V8_HELPER_PATH_DENIED')
        helper_sha = hashlib.sha256(helper.read_bytes()).hexdigest()
        require(env.get(INPUT_HELPER_SHA) == helper_sha, 'V8_CHILD_HELPER_DIGEST_MISMATCH')
        launch = read_private_json('launch-attempt.json')
        require(launch.get('run_id') == RUN_ID and launch.get('offer_ref') == OFFER_REF
                and launch.get('source') == SOURCE and launch.get('helper_sha256') == helper_sha
                and launch.get('baseline', {}).get('commit') == BASELINE_COMMIT
                and launch.get('receiver_bound_run') == RUN_ID
                and launch.get('window_created') is False and launch.get('automatic_retry') is False,
                'V8_CHILD_LAUNCH_RECORD_MISMATCH')
        raw, service_id = env.pop(INPUT_BINDING), env.pop(INPUT_SERVICE)
        env.pop(INPUT_HELPER_SHA, None)
        old, enrollment, digest = validate_inputs(raw, service_id, env, deps)
        require(read_private_json('receiver-binding.json') == planned_binding(old),
                'V8_CHILD_RECEIVER_RECORD_MISMATCH')
        os.umask(0o077)
        private_json('child-attempt.json', {'run_id': RUN_ID, 'pid': os.getpid(),
            'started_at': now().isoformat(), 'window_created': False, 'automatic_retry': False})
        read_source(env, deps, enrollment, digest)
        phase = 'V8_RESUME_VOICE_WARMUP_HELD_NO_START'
        deps.narrate_mp3('Teste local da voz da NIA.')
        deps.prepare_recognizer()
        phase = 'V8_RESUME_META_PREFLIGHT_HELD_NO_START'
        line = deps.V6ExclusiveMetaLine(access_token=env['NEXUS_V6_META_ACCESS_TOKEN'],
                                      graph_version='v27.0', enabled=True)
        require(line.verify(access_token=env['NEXUS_V6_META_ACCESS_TOKEN'],
                graph_version='v27.0', phone_number_id=deps.PHONE) is True,
                'V8_META_LINE_UNVERIFIED')
        phase = 'V8_RESUME_MEDIA_PREFLIGHT_HELD_NO_START'
        media_count = verify_media(root, env, deps)
        phase = 'V8_RESUME_SOURCE_PREFLIGHT_HELD_NO_START'
        read_source(env, deps, enrollment, digest)
        phase = 'V8_RESUME_GOOGLE_PREFLIGHT_HELD_NO_START'
        expires_at, valid_until = verify_google(env, deps, enrollment)
        require(operator_read_allowed(env, deps), 'V8_PRIVATE_AUTHORITY_CHANGED')
        private_json('preflight.json', {'status': 'V8_RESUME_PREFLIGHT_READY_NO_START',
            'run_id': RUN_ID, 'source': SOURCE, 'verified_at': now().isoformat(),
            'media_assets_ready': media_count, 'voice_prewarmed_same_process': True,
            'receiver_bound_run': RUN_ID, 'automatic_retry': False})

        # The finite clock starts ONLY after the expensive preflight above.
        opened = now()
        slots = candidates(opened)
        document = dict(run_id=RUN_ID, offer_ref=OFFER_REF, recipient=old['sender'],
            service_id=service_id, **slots[0], opens_at=opened.isoformat(),
            closes_at=(opened + timedelta(minutes=20)).isoformat(),
            authority_until=(opened + timedelta(minutes=25)).isoformat(),
            calendar_summary='NEXUS — Testes', additional_slots=slots[1:])
        raw_config = compact(document)
        config = deps.SoloPilotConfig.parse(raw_config, now=now())
        require(config.authority_until + timedelta(minutes=2) < expires_at
                and config.authority_until <= valid_until, 'V8_GOOGLE_AUTHORITY_WINDOW_TOO_SHORT')
        require(config.ingress_binding(enrollment['clinic_id']) == planned_binding(old),
                'V8_NEW_RECEIVER_BINDING_MISMATCH')
        env['NEXUS_V6_PILOT_CONFIG_JSON'] = raw_config
        private_json('config.json', document)
        private_json('prepare-attempt.json', {'config': document, 'baseline': baseline,
            'source': SOURCE, 'receiver_bound_run': RUN_ID, 'automatic_retry': False})
        phase = 'V8_RESUME_PREPARE_OUTCOME_UNKNOWN_NO_RETRY'
        receipt = {}
        result = deps.provision_once(env, receipt=receipt)
        revision = receipt.get('policy_revision')
        prepared = (result == PREPARED and type(revision) is int and revision > 0
                    and set(receipt) == {'policy_revision'})
        safe_result = result if type(result) is str and SAFE_STATUS.fullmatch(result) else phase
        saved = {'status': safe_result}
        if type(revision) is int and revision > 0:
            saved['policy_revision'] = revision
        private_json('receipt.json', saved)
        require(prepared, safe_result)
        phase = 'V8_RESUME_PREPARED_LOCAL_HANDOFF_HELD_NO_RETRY'
        env['NEXUS_V6_PILOT_APPROVED_POLICY_REVISION'] = str(revision)
        require(now() < config.closes_at - timedelta(minutes=6), 'V8_RESUME_START_WINDOW_TOO_SHORT')
        require(operator_read_allowed(env, deps), 'V8_PRIVATE_AUTHORITY_CHANGED')
        private_json('driver-attempt.json', {'run_id': RUN_ID, 'source': SOURCE,
            'attempted_at': now().isoformat(), 'same_process': True, 'automatic_retry': False})
        phase = 'V8_RESUME_DRIVER_OUTCOME_REQUIRES_REVIEW'
        driver_called = True
        result = deps.driver.main(env, ['run'])
        require(type(result) is int and result in (0, 2), 'V8_DRIVER_RESULT_UNAVAILABLE_REVIEW')
        private_json('child-result.json', {'status': 'V8_ORIGINAL_DRIVER_RETURNED',
            'exit_code': result, 'run_id': RUN_ID, 'automatic_retry': False})
        return result
    except (Exception, KeyboardInterrupt) as error:
        # Original driver.main owns STOP once entered, including exceptions.
        # Only a known PREPARE ACK + local pre-driver failure permits this STOP.
        if prepared and not driver_called:
            try:
                stopped = deps.driver.stop_once(env, config, enrollment, policy_revision=revision)
                if type(stopped) is str and SAFE_STATUS.fullmatch(stopped):
                    private_json('local-abort-stop.json', {'status': stopped})
                    print(stopped, flush=True)
            except Exception:
                print('V8_LOCAL_ABORT_STOP_UNKNOWN_PRIVATE_REVIEW', flush=True)
        reason = safe_reason(error, phase)
        try:
            private_json('child-result.json', {'status': reason, 'run_id': RUN_ID,
                'prepare_acknowledged': prepared, 'driver_called': driver_called,
                'automatic_retry': False})
        except Exception:
            pass
        print(reason, flush=True)
        return 2


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args == []:
        return parent_main()
    if args == ['--run']:
        return child_main()
    print('V8_RESUME_HELPER_ARGUMENTS_DENIED', flush=True)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
