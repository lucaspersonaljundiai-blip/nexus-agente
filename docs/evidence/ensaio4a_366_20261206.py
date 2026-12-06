"""Ensaio 4a do candidato #366 (local, descartavel, numeros ficticios, sem rede externa).

Uso: python ensaio4a.py <repo_dir> <fase>  (fase: open | continue | switchoff)
- open:      receptor real (gunicorn, papel runtime) ja rodando; envia webhooks e roda o worker (dono).
- continue:  roda so o worker do codigo em <repo_dir> sobre o banco existente (ensaio de rollback).
- switchoff: mesmo codigo, worker com NEXUS_V8_NIA_V1_CONTEXT_ENABLED desligado sobre o banco
             deixado pela fase open com o interruptor ligado (rollback por interruptor).
"""
import base64, hashlib, hmac, json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

REPO, PHASE = sys.argv[1], sys.argv[2]
sys.path.insert(0, REPO)
os.chdir(REPO)
os.environ['NEXUS_V8_MULTI_PATIENT'] = 'YES'

import psycopg
from scripts.v8_intake_store import CALENDAR, CLINIC, V8IntakeStore
from scripts.v8_intake_worker import FreshIntakeCoordinator, verify_intake_evidence
from scripts.v8_multi_ingress import V8MultiIngress
from scripts.v8_multi_worker import MultiWorker, list_attendances
from scripts.v8_multi_unrouted import UnroutedDrain
from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_store import V8SessionStore
from scripts.v8_session_worker import SessionCoordinator, utcnow
from tests.test_v8_intake_protocol import image

OWN = os.environ['OWN']
SECRET = os.environ['SECRET'].encode()
KEY = base64.b64decode(os.environ['KEY_B64'])
PHONE, PRO = '1368227223044885', '5511900000099'
URL = 'http://127.0.0.1:8099/webhooks/whatsapp/v6'
A, B, C, D = '5511900004001', '5511900004002', '5511900004003', '5511900004004'
now = lambda: datetime.now(timezone.utc)
conn = lambda: psycopg.connect(OWN, sslmode='require')
auth = lambda: True
sess = V8SessionStore(conn, current_authority=auth, enabled=True)
intake = V8IntakeStore(conn, current_authority=auth, enabled=True)
sent = []
# provider_id unico por processo: o ensaio roda fases em processos separados sobre o mesmo banco
# e provider_id tem UNIQUE no outbox (um contador que recomeca do zero colide e vira revisao).
RUN = '%d.%d' % (os.getpid(), int(time.time()))


class Transport:
    def __init__(self, patient): self.patient = patient
    def send_intake_once(self, payload, *, snapshot, digest_key, presentation):
        assert snapshot['patient_sender'] == self.patient
        sent.append((self.patient, 'intake', json.dumps(payload, ensure_ascii=False)[:4000]))
        return SimpleNamespace(state='ACCEPTED', provider_id='wamid.out%s.%d' % (RUN, len(sent)))
    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        assert session['patient_sender'] == self.patient
        sent.append((self.patient, kind, ''))
        return SimpleNamespace(state='ACCEPTED', provider_id='wamid.out%s.%d' % (RUN, len(sent)))


class Img:
    def resolve(self): return image(expires_at=now() + timedelta(days=20))


class Cal:
    def availability(self, candidates):
        return dict(status='AVAILABLE', slots=list(candidates), checked_at=now().isoformat())


def factory(item):
    snap = (sess if item['kind'] == 'SESSION' else intake).snapshot(item['id'])
    p = snap['patient_sender']
    b = dict(session_id=item['id'], clinic_id=snap['clinic_id'], calendar_id=snap['calendar_id'], sender=p,
             professional_sender=snap['professional_sender'], phone_id=PHONE)
    co = SessionCoordinator(store=sess, session_id=item['id'], binding=b, app_secret=SECRET, digest_key=KEY,
                            transport=Transport(p), calendar=Cal(), image_authority=Img())
    if item['kind'] == 'SESSION':
        return co
    extra = {}
    if 'v1_context' in __import__('inspect').signature(FreshIntakeCoordinator).parameters:
        extra['v1_context'] = os.environ.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED') == 'YES'
    return FreshIntakeCoordinator(store=intake, intake_id=item['id'], binding=b, app_secret=SECRET, digest_key=KEY,
                                  transport=Transport(p), session_coordinator=co, image_authority=Img(), **extra)


owner_ing = V8MultiIngress(store=sess, intake_store=intake, app_secret=SECRET, digest_key=KEY, open_new=True,
                           base_binding=dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_sender=PRO, professional_id='prof-1', unit_id='unit-1',
                                             phone_id=PHONE))
drain = UnroutedDrain(store=sess, ingress=owner_ing, clinic_id=CLINIC, phone_id=PHONE, app_secret=SECRET,
                      digest_key=KEY, clock=utcnow, notify=lambda *a: 'SKIPPED')
mw = MultiWorker(lister=lambda: list_attendances(sess), factory=factory, clock=utcnow, unrouted=drain.drain)
N = [int(time.time())]


def post(sender, *, text=None, token=None, context=None, forge=False):
    N[0] += 1
    ev = {'id': 'wamid.ensaio%d' % N[0], 'from': sender, 'timestamp': str(int(now().timestamp()))}
    if text is not None:
        ev.update(type='text', text={'body': text})
    else:
        ev.update(type='interactive', context={'id': context},
                  interactive=dict(type='button_reply', button_reply=dict(id=token, title='x')))
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE}, 'messages': [ev]}}]}]}).encode()
    sig = 'sha256=' + hmac.new(b'x' * 40 if forge else SECRET, raw, hashlib.sha256).hexdigest()
    req = urllib.request.Request(URL, data=raw, method='POST', headers={
        'Content-Type': 'application/json', 'X-Hub-Signature-256': sig,
        'Host': 'nexus-v6-standby-teste.onrender.com', 'X-Forwarded-Proto': 'https'})
    try:
        return urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code


def ticks(k=4):
    out = []
    for _ in range(k):
        out.append(mw.tick())
    return out


def iid(who):
    d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=who)
    return intake.latest_for_sender(clinic_id=CLINIC, sender_digest=d, calendar_id=CALENDAR)


def view(who):
    i = iid(who)
    if i is None:
        return None
    s = intake.snapshot(i)
    st = s['state']
    return dict(stage=st['stage'], answers=sorted(st.get('answers', {})), conversation=st.get('conversation'),
                revision=s['revision'])


def events(who):
    with conn() as c:
        return [r[0] for r in c.execute(
            "select event_kind from nexus_v7_test.v8_intake_events where intake_id=%s order by created_at, event_ref",
            (iid(who),)).fetchall()]


def last_prompt(who):
    msgs = intake.list_messages(iid(who), with_presentation=True)
    return [m for m in msgs if m['state'] == 'ACCEPTED' and m['actions']][-1]


def tap(who, choice):
    p = last_prompt(who)
    act = next(a for a in p['actions'] if a['choice'] == choice)
    return post(who, token=act['token'], context=p['provider_id'])


def mine(who):
    return [k for r, k, _ in sent if r == who]


def say(label, value):
    print('%-58s %s' % (label, value), flush=True)


if PHASE == 'open':
    say('forjado -> HTTP', post(C, text='Oi', forge=True))
    say('forjado: atendimento aberto?', iid(C))
    # A: abertura composta + texto livre no meio do questionario V1
    say('A "Oi, quero agendar" -> HTTP', post(A, text='Oi, quero agendar'))
    say('A ticks', ticks())
    say('A estado', view(A)); say('A mensagens', mine(A))
    before = view(A)
    say('A "Eu gosto de manhã" -> HTTP', post(A, text='Eu gosto de manhã'))
    say('A ticks', ticks())
    after = view(A)
    say('A estado', after); say('A mensagens', mine(A))
    say('A ultima msg (trecho)', [t for r, k, t in sent if r == A][-1][:300])
    say('A etapa e respostas iguais?', (before['stage'], before['answers']) == (after['stage'], after['answers']))
    # A responde todo o questionario por botoes
    for ch in ('1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', 'CONFIRM'):
        tap(A, ch); ticks()
    say('A estado final', view(A)); say('A eventos', events(A))
    d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=A)
    say('A sessao promovida (fase)', (sess.snapshot(sess.latest_for_sender(clinic_id=CLINIC, sender_digest=d,
        calendar_id=CALENDAR)) or {}).get('phase'))
    # B: abertura simples + pergunta de valor
    say('B "Oi" -> HTTP', post(B, text='Oi')); ticks()
    say('B "Quanto custa a consulta?" -> HTTP', post(B, text='Quanto custa a consulta?')); ticks()
    say('B estado', view(B)); say('B mensagens', mine(B)); say('B eventos', events(B))
    # C: negacao composta nao abre questionario
    say('C "Oi, não quero agendar" -> HTTP', post(C, text='Oi, não quero agendar')); ticks()
    say('C estado', view(C)); say('C mensagens', mine(C))
    # D: fica aberto no meio do questionario com contexto V1 (para o rollback)
    post(D, text='Bom dia, gostaria de marcar uma consulta'); ticks()
    post(D, text='prefiro à tarde'); ticks()
    tap(D, '1'); ticks()
    say('D estado (deixado aberto)', view(D)); say('D mensagens', mine(D)); say('D eventos', events(D))
    say('profissional recebeu algo?', PRO in [r for r, _, _ in sent])
    say('destinatarios', sorted({r for r, _, _ in sent}))
    # runtime nao altera estado
    try:
        with psycopg.connect(os.environ['RT_DSN'], sslmode='require') as c:
            c.execute("update nexus_v7_test.v8_intake_states set revision=revision")
        say('runtime UPDATE v8_intake_states', 'PERMITIDO (FALHA)')
    except psycopg.errors.InsufficientPrivilege:
        say('runtime UPDATE v8_intake_states', 'negado (InsufficientPrivilege)')
elif PHASE == 'switchoff':
    assert os.environ.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED') != 'YES'
    say('interruptor V1 no worker', os.environ.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED', '(ausente)'))
    say('D antes (aberto com contexto V1)', view(D))
    say('D proximo botao -> HTTP', tap(D, 'CONFIRM' if any(a['choice'] == 'CONFIRM' for a in last_prompt(D)['actions']) else '1'))
    say('D ticks', ticks())
    say('D estado', view(D)); say('D mensagens novas', mine(D))
    before = view(D)
    say('D "prefiro de manhã" (desligado) -> HTTP', post(D, text='prefiro de manhã')); ticks()
    after = view(D)
    say('D estado depois do texto livre', after); say('D mensagens novas', mine(D))
    say('D texto livre sem mudanca?', before == after)
    for _ in range(14):
        v = view(D)
        if v is None:  # promovido: o atendimento sai da busca por remetente
            break
        acts = [a['choice'] for a in last_prompt(D)['actions']]
        tap(D, 'CONFIRM' if 'CONFIRM' in acts else acts[0]); ticks()
    say('D estado final', view(D)); say('D eventos', events(D))
    d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=D)
    sid = sess.latest_for_sender(clinic_id=CLINIC, sender_digest=d, calendar_id=CALENDAR)
    say('D sessao promovida (fase)', (sess.snapshot(sid) or {}).get('phase') if sid else None)
    F, E = '5511900004006', '5511900004005'
    say('F "Oi, quero agendar" (desligado) -> HTTP', post(F, text='Oi, quero agendar')); ticks()
    say('F estado', view(F)); say('F mensagens', mine(F)); say('F eventos', events(F) if iid(F) else None)
    say('E "Oi" (desligado) -> HTTP', post(E, text='Oi')); ticks()
    say('E estado', view(E)); say('E mensagens', mine(E))
    say('worker halted/reviews', (getattr(mw, 'halted', None), getattr(mw, 'pending_reviews', None)))
    say('profissional recebeu algo?', PRO in [r for r, _, _ in sent])
    say('destinatarios', sorted({r for r, _, _ in sent}))
else:
    # rollback: codigo de <repo> abre o atendimento D criado pelo candidato
    try:
        say('D snapshot no codigo antigo', view(D))
    except Exception as e:
        say('D snapshot no codigo antigo', 'ERRO %s %s' % (type(e).__name__, e))
    try:
        say('D tap proxima resposta -> HTTP', tap(D, 'CONFIRM'))
    except Exception as e:
        say('D tap', 'ERRO %s %s' % (type(e).__name__, e))
    try:
        say('worker ticks', ticks())
    except Exception as e:
        say('worker ticks', 'ERRO %s %s' % (type(e).__name__, e))
    say('worker halted/reviews', (getattr(mw, 'halted', None), getattr(mw, 'pending_reviews', None)))
    try:
        say('D estado depois', view(D)); say('D mensagens novas', mine(D))
    except Exception as e:
        say('D estado depois', 'ERRO %s %s' % (type(e).__name__, e))
    try:
        say('A (completo, promovido) snapshot', view(A))
    except Exception as e:
        say('A snapshot', 'ERRO %s %s' % (type(e).__name__, e))
    say('E "Oi" (novo paciente no codigo antigo) -> HTTP', post('5511900004005', text='Oi'))
    try:
        say('E ticks', ticks())
        say('E estado', view('5511900004005'))
    except Exception as e:
        say('E', 'ERRO %s %s' % (type(e).__name__, e))
