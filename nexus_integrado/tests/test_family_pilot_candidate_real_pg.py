"""Opt-in PostgreSQL acceptance for exactly candidate 17fe367b (not yet run).

Real psycopg/SQL/migrations/commits; synthetic owner, Calendar transport and input.
No WSGI/authentication, real Google/Meta, shared-occupancy or deadline proof.
The historical deadline harness and its 3207d0c pin are intentionally unchanged.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, urlencode
import argparse
import ast
import copy
import hashlib
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile

CANDIDATE = 'f0f7613adbad0b0ca1e707e0b1566d96f0a37e53'
WORKFLOW = 'NEXUS — candidato PostgreSQL manual'
KEY = b'synthetic-only-candidate-fixture-key-20261027'
CLINIC, SENDER = 'local-candidate-fixture', '00000000000'


def verify_source(root):
    if not __debug__:
        raise RuntimeError('Assertions required; do not use python -O')
    manifest = json.loads(Path(__file__).with_suffix('.manifest.json').read_text())
    if manifest['candidate_commit'] != CANDIDATE:
        raise RuntimeError('Unexpected manifest candidate')
    for name, expected in manifest['blobs'].items():
        raw = (root / name).read_bytes()
        actual = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if actual != expected:
            raise RuntimeError('Candidate blob differs: ' + name)
        if name.endswith('.py'):
            ast.parse(raw, filename=name)
    return manifest


def command(args):
    result = subprocess.run([str(x) for x in args], capture_output=True, timeout=25)
    if result.returncode:
        raise RuntimeError(Path(args[0]).name + ' failed; no PostgreSQL pass')


@contextmanager
def disposable_database(mode):
    # No ambient DSN, user-supplied remote target or credential discovery.
    if any(k.startswith('PG') for k in os.environ):
        raise RuntimeError('Ambient PG settings forbidden')
    if mode == 'github':
        if (os.environ.get('GITHUB_ACTIONS') != 'true'
                or os.environ.get('GITHUB_WORKFLOW') != WORKFLOW):
            raise RuntimeError('Disposable service mode requires the reviewed manual workflow')
        # Public synthetic fixture credentials; never a production secret.
        yield 'postgresql://nexus_fixture:nexus_fixture@127.0.0.1:55449/nexus_fixture', None
        return
    if os.geteuid() == 0:
        raise RuntimeError('Local fixture requires a non-root executor')
    username = pwd.getpwuid(os.geteuid()).pw_name
    binaries = {name: shutil.which(name) for name in ('postgres', 'initdb', 'pg_ctl')}
    if not all(binaries.values()):
        raise RuntimeError('Official PostgreSQL binaries must already be installed')
    root = Path(tempfile.mkdtemp(prefix='nx17-'))
    data, sock = root / 'data', root / 's'
    sock.mkdir(mode=0o700)
    attempted = False
    safe_to_remove = True
    try:
        command([binaries['initdb'], '-D', data, '--no-locale', '--encoding=UTF8',
                 '--auth-local=peer', '--auth-host=reject', '--username=' + username])
        with (data / 'postgresql.conf').open('a') as f:
            f.write("\nlisten_addresses=''\nunix_socket_directories='" + str(sock)
                    + "'\nunix_socket_permissions=0700\nport=55449\n")
        attempted, safe_to_remove = True, False
        command([binaries['pg_ctl'], '-D', data, '-l', root / 'server.log', '-w', '-t', '15', 'start'])
        dsn = 'postgresql://' + quote(username, safe='') + '@/postgres?'
        yield dsn + urlencode({'host': str(sock), 'port': 55449}), data
    finally:
        if attempted:
            status = subprocess.run([binaries['pg_ctl'], '-D', str(data), 'status'],
                                    capture_output=True, timeout=5)
            if status.returncode == 0:
                command([binaries['pg_ctl'], '-D', data, '-m', 'fast', '-w', '-t', '10', 'stop'])
                safe_to_remove = True
            elif status.returncode == 3:
                safe_to_remove = True
            else:
                raise RuntimeError('Cluster status uncertain; retained ' + str(root))
        if safe_to_remove:
            shutil.rmtree(root)


def run_scenario(source_root, dsn, data):
    import psycopg
    from nexus_adaptacao import family_pilot_pg as pilot
    from nexus_adaptacao import family_contacts_pg as contacts
    from nexus_adaptacao.family_pilot_migration import install_schema
    from nexus_adaptacao.family_calendar_write_pg import BookingBinding, FamilyCalendarWritePG
    from nexus_adaptacao.calendar_write_candidate import (
        CalendarWriteCandidate, HttpResponse, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
    )

    def connect():
        return psycopg.connect(dsn, connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000')

    with connect() as conn:
        version = int(conn.execute('SHOW server_version_num').fetchone()[0])
        assert 160000 <= version < 170000, 'PostgreSQL 16 required'
        assert conn.execute("SELECT COUNT(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0] == 0, 'Empty disposable database required'
        if data is not None:
            assert conn.execute('SELECT inet_server_addr() IS NULL').fetchone()[0]
            assert conn.execute('SHOW listen_addresses').fetchone()[0] == ''
            assert Path(conn.execute('SHOW data_directory').fetchone()[0]).resolve() == data.resolve()
        else:
            assert conn.execute('SELECT current_database(),current_user').fetchone() == ('nexus_fixture', 'nexus_fixture')
        install_schema(conn.cursor())
        conn.execute(contacts._SCHEMA)
    for migration in ('family_confirmation_provenance_v1.sql',
                      'family_calendar_write_v1.sql', 'family_calendar_audit_outcomes_v1.sql'):
        with connect() as conn:
            # The exact reviewed files own BEGIN/COMMIT. No runtime migration.
            conn.autocommit = True
            conn.execute((source_root / 'sql' / migration).read_text())

    digest = pilot._digest(KEY, 'family_contact', CLINIC, SENDER)
    with connect() as conn:
        now = conn.execute('SELECT CLOCK_TIMESTAMP()').fetchone()[0]
        conn.execute('INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES(%s,%s,%s,TRUE)', (CLINIC, 'PAI', digest))
        conn.execute("INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at) VALUES(%s,%s,%s)",
                     (CLINIC, now - timedelta(seconds=5), now + timedelta(seconds=295)))
        conn.execute("INSERT INTO nexus_family_pilot_sessions(clinic_id,contact_digest,stage,motive,visit_kind) VALUES(%s,%s,'exams','fictional','first')", (CLINIC,digest))
    intent = WriteIntent(CLINIC, 'fixture@example.invalid', 'fixture-professional',
        'fixture-unit', 'fixture-booking', 'fixture-operation', 'create',
        now + timedelta(days=1), now + timedelta(days=1, minutes=30))
    template = BookingBinding(intent, 'fixture-slot', digest, '0'*64, '0'*64,
                              'synthetic-map-v1', 'synthetic-evidence-v1')

    class SyntheticAuthority:
        # Explicit test capability, NOT the production/common CREATE owner.
        def begin(self, cur):
            cur.execute('SELECT pg_advisory_xact_lock(8602717)')
        def check(self, cur, binding):
            cur.execute('SELECT consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s', (CLINIC,digest))
            return (cur.fetchone() == (True,) and binding.intent == intent
                    and binding.contact_digest == digest and binding.slot_id == template.slot_id)
        __call__ = check
        reconcile = check
        def options(self, cur):
            return (('Fictional mapped slot', template),)
        def record_selection(self, cur, offer, slot, event, selected):
            assert slot == template.slot_id
        def revalidate_selection(self, cur, binding, offer):
            return self.check(cur,binding)
        def prepare(self, cur, binding):
            assert self.check(cur,binding)
        def claim(self, cur, binding, *, recovery=False):
            assert self.check(cur,binding)
        def finalize(self, cur, binding, outcome):
            assert self.check(cur,binding) and outcome.event_id == intent.event_id

    scope = SyntheticAuthority()
    @contextmanager
    def provider(clinic, sender):
        assert (clinic,sender) == (CLINIC,digest)
        yield scope
    @contextmanager
    def authority(binding):
        yield scope

    calls, external = [], {}
    grant = TestCalendarGrant(CLINIC,intent.calendar_id,intent.professional_id,intent.unit_id,
        now+timedelta(hours=1),'synthetic-token-never-send',(WRITE_SCOPE,),True)

    def transport(request):
        # This callable has no HTTP client/socket. It is NOT a real provider.
        calls.append(request.method)
        if request.method == 'GET':
            return HttpResponse(200,copy.deepcopy(external['event'])) if external else HttpResponse(404)
        assert request.method == 'POST'
        with connect() as independent:
            assert independent.execute('SELECT state FROM nexus_family_calendar_writes').fetchone() == ('attempted',)
            assert independent.execute('SELECT delivery_state,reply_text FROM nexus_family_pilot_events WHERE event_digest=%s', (confirmation_digest,)).fetchone() == ('none','')
        external['event'] = copy.deepcopy(request.body)
        external['event']['etag'] = '"fixture-v1"'
        return HttpResponse(201,copy.deepcopy(external['event']))

    def factory(binding, guard):
        return CalendarWriteCandidate(grant,transport=transport,clock=lambda:now,prewrite_check=guard)
    def adapter():
        return FamilyCalendarWritePG(connect,authority,factory,enabled=True)

    def message(event,body,kind='text'):
        item = {'from':SENDER,'id':'fixture.'+event,'type':'text','text':{'body':body}}
        if kind != 'text':
            item = {'from':SENDER,'id':'fixture.'+event,'type':'interactive',
                    'interactive':{'type':kind,kind:{'id':body}}}
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'value':{
            'metadata':{'phone_number_id':pilot.TEST_NUMBER},'messages':[item]}}]}]}).encode()

    def ingest(raw):
        return pilot.ingest_pilot_message(raw,clinic_id=CLINIC,digest_key=KEY,
            test_phone_number_id=pilot.TEST_NUMBER,dsn=dsn,offer_ttl_seconds=180,
            calendar_enabled=True,calendar_provider=provider,calendar_adapter=adapter())

    assert ingest(message('exams','2'))['ack_authorized']
    with connect() as observer:
        offer = json.loads(observer.execute('SELECT offer_snapshot FROM nexus_family_pilot_sessions').fetchone()[0])
    assert ingest(message('selection',pilot._offer_code(offer,template.slot_id,'select',KEY),'list_reply'))['ack_authorized']
    confirmation = message('confirmation',pilot._offer_code(offer,template.slot_id,'confirm',KEY),'button_reply')
    accepted = ingest(confirmation)  # Application-owned context commits before returning.
    confirmation_digest = accepted['event_digest']
    assert accepted['ack_authorized'] and accepted['new'] and accepted['reply'] is None

    def snapshot():
        # New, separate backend connection; never read your own uncommitted writes.
        with connect() as observer:
            booking = observer.execute('SELECT COUNT(*) FROM nexus_family_pilot_bookings').fetchone()[0]
            journal = observer.execute('SELECT state,revision FROM nexus_family_calendar_writes').fetchall()
            events = observer.execute('SELECT event_digest,delivery_state,reply_text,reply_payload FROM nexus_family_pilot_events ORDER BY event_digest').fetchall()
            audit = observer.execute('SELECT COUNT(*) FROM nexus_family_pilot_audit').fetchone()[0]
            return booking,journal,events,audit

    before = snapshot()
    assert before[0] == 1 and before[1] == [('staged',0)] and len(before[2]) == 3 and before[3] == 3
    assert next(row[1:] for row in before[2] if row[0] == confirmation_digest) == ('none','',None)
    assert calls == [], 'No provider even simulated before committed stage'
    duplicate = ingest(confirmation)
    assert duplicate['ack_authorized'] and duplicate['new'] is False
    assert snapshot() == before, 'Replay duplicated booking/journal/event/audit'

    applied = adapter().process(CLINIC,intent.operation_id)
    assert applied.persisted and applied.state == 'applied' and applied.confirmation_queued
    after = snapshot()
    assert after[0] == 1 and after[1] == [('applied',1)] and len(after[2]) == 3
    row = next(row for row in after[2] if row[0] == confirmation_digest)
    assert row[1] == 'queued' and row[2] and row[3] is None
    assert calls == ['GET','POST']
    assert adapter().process(CLINIC,intent.operation_id).state == 'applied'
    assert ingest(confirmation)['new'] is False
    assert snapshot() == after and calls == ['GET','POST'], 'Replay duplicated provider call/outbox'
    return {'server_version_num':version,'committed_stage_visible_in_new_connection':True,
            'ingest_replay_no_duplicate':True,'applied_and_outbox_visible_together':True,
            'journal_replay_no_new_provider_call':True,'bookings':1,'journal_rows':1,
            'events':3,'synthetic_provider_methods':calls,'real_provider_calls':0}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-root',type=Path,required=True,help='Exact nexus_integrado directory')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check-only',action='store_true')
    modes.add_argument('--run-local',action='store_true')
    modes.add_argument('--run-github-service',action='store_true')
    args = parser.parse_args()
    root = args.source_root.resolve()
    manifest = verify_source(root)
    if args.check_only:
        print(json.dumps({'static_only':True,'postgres_real_executed':False,
                          'candidate':CANDIDATE,'verified_blobs':len(manifest['blobs'])}))
        return
    sys.path.insert(0,str(root))
    with disposable_database('github' if args.run_github_service else 'local') as (dsn,data):
        result = run_scenario(root,dsn,data)
    print(json.dumps({'postgres_real_executed':True,'candidate':CANDIDATE,
        'scope':'real PostgreSQL; synthetic Calendar/owner/auth inputs; no live integration',
        'result':result},sort_keys=True))


if __name__ == '__main__':
    main()
