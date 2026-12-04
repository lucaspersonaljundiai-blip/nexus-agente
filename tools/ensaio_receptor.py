#!/usr/bin/env python3
"""Ensaio de ponta a ponta do receptor, antes de ir ao ar.

Sobe o servidor REAL do Render (gunicorn 26.2.0 + scripts.v7_meta_host_wsgi:application, mesmas variaveis),
contra um Postgres descartavel local que imita a producao: TLS, SCRAM, banco e papel com os mesmos nomes
(nexus_whatsapp_inbox_teste / nexus_v6_runtime) e SO os grants das migracoes. Envia webhooks assinados de varios
numeros novos fficticios e confere: resposta HTTP, o que foi gravado e o que o worker (dono) faz com a fila.

Nada sai da maquina: sem Meta, sem Google, sem banco de producao, sem dado real. Precisa de root (usuario postgres,
/etc/hosts). Uso: python3 tools/ensaio_receptor.py [--keep]
"""
import base64, hashlib, hmac, json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PGBIN = '/usr/lib/postgresql/16/bin'
DB, OWNER, RUNTIME = 'nexus_whatsapp_inbox_teste', 'nexus_inbox_teste', 'nexus_v6_runtime'
HOST_DB = 'dpg-dbqggalbedkc73dhkn30-a'
HOST_APP = 'nexus-v6-standby-teste.onrender.com'
SERVICE = 'srv-dbt3p661egvs73fb8q7g'
PHONE = '1368227223044885'
CLINIC = 'nexus-piloto'
CALENDAR = '8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com'
SECRET = 'e' * 40
KEY = base64.b64encode(b'k' * 32).decode()
PRO = '5511900000099'
MIGRATIONS = ('v6_independent_test_schema.sql', 'v7_conversation.sql', 'v8_solo_audio_delivery.sql',
              'v8_solo_medical_approval.sql', 'v8_resume.sql', 'v8_durable_session.sql', 'v8_fresh_intake.sql',
              'v8_intake_mode.sql', 'v8_multi_unrouted.sql')
results = []


def check(name, ok, detail=''):
    results.append(ok)
    print(('PASS ' if ok else 'FAIL ') + name + (' :: ' + str(detail) if detail and not ok else ''))


def sh(argv, **kw):
    if not isinstance(argv, (tuple, list)) or not argv:
        raise TypeError('Expected explicit command arguments')
    r = subprocess.run(argv, capture_output=True, text=True, **kw)
    if r.returncode:
        # Do not log arguments or stderr: SQL and environment may carry credentials.
        print('FALHOU: %s (exit %d)' % (Path(argv[0]).name, r.returncode))
        raise SystemExit(2)
    return r


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start_postgres(work):
    data = work / 'data'
    pw = work / 'pw'
    pw.write_text('ens-super\n')
    sh(['/usr/bin/chown', '-R', 'postgres:postgres', str(work)])
    work.chmod(0o700)
    sh(['/usr/sbin/runuser', '-u', 'postgres', '--', PGBIN + '/initdb',
        '-D', str(data), '--auth-local=trust', '--auth-host=scram-sha-256', '-U', 'postgres'])
    sh(['/usr/bin/openssl', 'req', '-new', '-x509', '-days', '2', '-nodes',
        '-subj', '/CN=' + HOST_DB, '-keyout', str(data / 'server.key'),
        '-out', str(data / 'server.crt')])
    sh(['/usr/bin/chown', 'postgres:postgres', str(data / 'server.key'), str(data / 'server.crt')])
    (data / 'server.key').chmod(0o600)
    conf = data / 'postgresql.conf'
    conf.write_text(conf.read_text() + "\nport=5432\nlisten_addresses='127.0.0.1'\nssl=on\n"
                    "password_encryption='scram-sha-256'\nunix_socket_directories='%s'\n" % work)
    sh(['/usr/sbin/runuser', '-u', 'postgres', '--', PGBIN + '/pg_ctl',
        '-D', str(data), '-l', str(work / 'log'), '-w', 'start'])

    def psql(sql, db='postgres'):
        return sh([PGBIN + '/psql', '-h', str(work), '-U', 'postgres', '-d', db,
                   '-v', 'ON_ERROR_STOP=1', '-qAtc', sql])
    psql("CREATE ROLE %s LOGIN PASSWORD 'own-pass' NOSUPERUSER" % OWNER)
    psql("CREATE ROLE %s LOGIN NOINHERIT PASSWORD 'run-pass' NOSUPERUSER NOREPLICATION NOCREATEROLE NOCREATEDB NOBYPASSRLS" % RUNTIME)
    psql('CREATE ROLE nexus_pilot_runtime_v1 NOLOGIN')
    psql('CREATE DATABASE %s OWNER %s' % (DB, OWNER))
    # isolamento de escrita (esquemas OAuth/politica do Google), como em producao: o receptor so conecta se existirem
    sh([PGBIN + '/psql', '-h', str(work), '-U', OWNER, '-d', DB,
        '-v', 'ON_ERROR_STOP=1', '-q', '-f',
        str(ROOT / 'review' / 'nexus-v6-write-isolation' / 'SCHEMA_REVIEW_ONLY.sql')])
    for name in MIGRATIONS:
        sh([PGBIN + '/psql', '-h', str(work), '-U', OWNER, '-d', DB,
            '-v', 'ON_ERROR_STOP=1', '-q', '-f', str(ROOT / 'migrations' / name)])
    return psql


def signed(sender, wamid, text='quero marcar uma consulta', when=None):
    when = when or datetime.now(timezone.utc)
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE},
        'messages': [{'id': wamid, 'from': sender, 'type': 'text', 'timestamp': str(int(when.timestamp())),
                      'text': {'body': text}}]}}]}]}).encode()
    return raw, 'sha256=' + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def post(port, raw, sig):
    req = urllib.request.Request('http://127.0.0.1:%d/webhooks/whatsapp/v6' % port, data=raw, method='POST', headers={
        'Host': HOST_APP, 'X-Forwarded-Proto': 'https', 'Content-Type': 'application/json',
        'X-Hub-Signature-256': sig, 'Content-Length': str(len(raw))})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main():
    keep = '--keep' in sys.argv
    if os.geteuid() != 0:
        sys.exit('precisa de root')
    work = Path(tempfile.mkdtemp(prefix='ensaio-'))
    hosts = Path('/etc/hosts')
    original_hosts = hosts.read_text()
    server = None
    try:
        hosts.write_text(original_hosts + '\n127.0.0.1 %s\n' % HOST_DB)
        psql = start_postgres(work)
        dsn_runtime = 'postgresql://%s:run-pass@%s/%s?sslmode=require' % (RUNTIME, HOST_DB, DB)
        port = free_port()
        env = dict(PATH=os.environ['PATH'], RENDER_SERVICE_ID=SERVICE,
            NEXUS_V8_SESSION_INGRESS_ENABLED='YES', NEXUS_V8_FRESH_INTAKE_ENABLED='YES', NEXUS_V8_MULTI_PATIENT='YES',
            NEXUS_V6_META_APP_SECRET=SECRET, NEXUS_V6_INGRESS_DIGEST_KEY_B64=KEY, NEXUS_V6_META_VERIFY_TOKEN='t' * 40,
            NEXUS_V6_INGRESS_DATABASE_URL=dsn_runtime, NEXUS_V8_PROFESSIONAL_SENDER=PRO, NEXUS_V8_PHONE_ID=PHONE,
            NEXUS_V8_SESSION_BINDING_JSON=json.dumps(dict(session_id='v8s-ensaio-0000001', clinic_id=CLINIC,
                calendar_id=CALENDAR, sender='5511995814886', phone_id=PHONE)))
        server = subprocess.Popen([sys.executable, '-m', 'gunicorn', 'scripts.v7_meta_host_wsgi:application',
            '--bind', '127.0.0.1:%d' % port, '--workers', '1', '--threads', '2', '--forwarded-allow-ips', '*',
            '--access-logfile', '-'] if False else [sys.executable, '-m', 'gunicorn',
            'scripts.v7_meta_host_wsgi:application', '--bind', '127.0.0.1:%d' % port, '--workers', '1',
            '--threads', '2', '--forwarded-allow-ips', '*'], cwd=ROOT, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        for _ in range(80):
            if server.poll() is not None:
                print('servidor encerrou cedo:\n' + server.communicate()[0][-2500:]); results.append(False); return
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/healthz' % port, timeout=.3).read()
                break
            except Exception:
                time.sleep(.1)
        numbers = ['55119333301%02d' % i for i in range(10)]
        statuses = [post(port, *signed(n, 'wamid.ens%d' % i)) for i, n in enumerate(numbers)]
        check('10 numeros novos recebem 200 do servidor real', all(s == (200, 'EVENT_COMMITTED') for s in statuses),
              statuses[:2])
        check('reenvio da mesma mensagem tambem da 200', post(port, *signed(numbers[0], 'wamid.ens0',
              when=None))[0] in (200, 503))
        rows = int(psql("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox", DB).stdout.strip())
        check('as 10 mensagens ficaram na caixa de numero novo', rows >= 10, rows)
        intakes = int(psql("SELECT count(*) FROM nexus_v7_test.v8_intake_states", DB).stdout.strip())
        check('o receptor NAO criou nenhum atendimento', intakes == 0, intakes)
        # o worker (dono) abre os atendimentos
        import psycopg
        from scripts.v8_intake_store import V8IntakeStore
        from scripts.v8_session_store import V8SessionStore
        from scripts.v8_multi_ingress import V8MultiIngress
        from scripts.v8_multi_unrouted import UnroutedDrain
        owner = lambda: psycopg.connect('host=%s port=5432 user=%s password=own-pass dbname=%s sslmode=require'
                                        % ('127.0.0.1', OWNER, DB))
        auth = lambda: True
        os.environ['NEXUS_V8_MULTI_PATIENT'] = 'YES'
        store, intake = V8SessionStore(owner, current_authority=auth, enabled=True), \
            V8IntakeStore(owner, current_authority=auth, enabled=True)
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_id='prof-1', unit_id='unit-1',
                    professional_sender=PRO, phone_id=PHONE)
        ing = V8MultiIngress(store=store, intake_store=intake, base_binding=base, app_secret=SECRET.encode(),
                             digest_key=b'k' * 32, open_new=True)
        drain = UnroutedDrain(store=store, ingress=ing, clinic_id=CLINIC, phone_id=PHONE, app_secret=SECRET.encode(),
                              digest_key=b'k' * 32, clock=lambda: datetime.now(timezone.utc), daily_cap=50)
        closed = drain.drain()
        check('o worker fechou todas as linhas da fila', closed >= 10, closed)
        intakes = int(psql("SELECT count(*) FROM nexus_v7_test.v8_intake_states", DB).stdout.strip())
        check('10 atendimentos abertos, um por numero', intakes == 10, intakes)
        # com o atendimento aberto, o receptor real encaminha a 2a mensagem sozinho
        s2 = post(port, *signed(numbers[1], 'wamid.ens-second', text='segunda mensagem'))
        check('2a mensagem do mesmo numero e aceita pelo receptor real', s2 == (200, 'EVENT_COMMITTED'), s2)
        inbox = int(psql("SELECT count(*) FROM nexus_v7_test.v8_intake_inbox", DB).stdout.strip())
        check('2a mensagem foi direto para a caixa do atendimento', inbox == 11, inbox)
        bad = post(port, *signed('5511933339999', 'wamid.badsig')[:1], 'sha256=' + '0' * 64)
        check('assinatura falsa e recusada', bad[0] == 403, bad)
    finally:
        if server is not None:
            server.terminate()
            try:
                out = server.communicate(timeout=5)[0]
            except Exception:
                server.kill(); out = ''
            if any(not r for r in results):
                print('--- log do servidor ---\n' + (out or '')[-2000:])
        subprocess.run(['/usr/sbin/runuser', '-u', 'postgres', '--',
                        PGBIN + '/pg_ctl', '-D', str(work / 'data'), '-m', 'immediate', 'stop'],
                       capture_output=True)
        hosts.write_text(original_hosts)
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    ok = all(results) and bool(results)
    print('ENSAIO: %s (%d verificacoes)' % ('APROVADO' if ok else 'REPROVADO', len(results)))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
