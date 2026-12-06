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


LAST = {}


def post(sender, *, text=None, token=None, context=None, forge=False, wid=None, ts=None):
    """Envia um webhook assinado. wid/ts fixos = reentrega exata do mesmo evento (Meta reenvia igual)."""
    N[0] += 1
    wid = wid or 'wamid.ensaio%s.%d' % (RUN, N[0])
    ts = ts or str(int(now().timestamp()))
    LAST.update(sender=sender, text=text, token=token, context=context, wid=wid, ts=ts)
    ev = {'id': wid, 'from': sender, 'timestamp': ts}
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


def redeliver():
    """Reentrega exata do ultimo webhook (mesmo id, mesmo corpo, mesma assinatura)."""
    l = dict(LAST)
    return post(l['sender'], text=l['text'], token=l['token'], context=l['context'], wid=l['wid'], ts=l['ts'])


TICKS = []
FAILS = []


def ticks(k=4):
    out = []
    for _ in range(k):
        out.append(mw.tick())
    TICKS.extend(out)
    return out


def check(label, ok, detail=''):
    """Criterio assertivo: registra PASS/FAIL e o roteiro termina com codigo 1 se algum falhar."""
    print('%-6s %-58s %s' % ('PASS' if ok else 'FAIL', label, detail), flush=True)
    if not ok:
        FAILS.append(label)


def stuck_outbox():
    """Mensagens que ficaram pela metade (viram revisao privada): ATTEMPTED/UNKNOWN/REJECTED."""
    with conn() as c:
        tabs = [r[0] for r in c.execute(
            "select table_name from information_schema.columns where table_schema='nexus_v7_test' "
            "and table_name like '%%outbox%%' and column_name='state'").fetchall()]
        return {t: n for t in tabs for (n,) in [c.execute(
            "select count(*) from nexus_v7_test.%s where state in ('ATTEMPTED','UNKNOWN','REJECTED')" % t
        ).fetchone()] if n}


def sessions_of(who):
    d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=who)
    with conn() as c:
        return [r[0] for r in c.execute(
            "select phase from nexus_v7_test.v8_session_sessions where clinic_id=%s and sender_digest=%s",
            (CLINIC, d)).fetchall()]


def intakes_of(who):
    """Todos os atendimentos (questionarios) do remetente, abertos ou nao: (id, ...) em ordem de criacao."""
    d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=who)
    with conn() as c:
        return [r[0] for r in c.execute(
            "select intake_id from nexus_v7_test.v8_intake_states where clinic_id=%s and sender_digest=%s "
            "order by created_at, intake_id", (CLINIC, d)).fetchall()]


def no_review(label):
    # INTAKE_REVIEW_<etapa> e etapa normal de confirmacao do questionario; revisao privada = HOLD/PRIVATE_REVIEW
    bad = [t for t in TICKS if any(k in str(t) for k in ('HOLD', 'PRIVATE_REVIEW', 'HALT'))]
    check(label + ': worker sem revisao/parada', not bad and not getattr(mw, 'halted', set())
          and not getattr(mw, 'pending_reviews', {}), str(bad[:3]))
    check(label + ': nenhuma mensagem pela metade no outbox', not stuck_outbox(), str(stuck_outbox()))


def isolation(label, patients):
    rec = {r for r, _, _ in sent}
    check(label + ': nada para o profissional', PRO not in rec)
    check(label + ': so pacientes ficticios esperados recebem', rec <= set(patients), str(sorted(rec)))


def finish():
    print('RESUMO %s: %d criterio(s) FAIL %s' % (PHASE, len(FAILS), FAILS), flush=True)
    sys.exit(1 if FAILS else 0)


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
    check('forjado -> HTTP 403', post(C, text='Oi', forge=True) == 403)
    check('forjado: nenhum atendimento aberto', iid(C) is None)
    # A: abertura composta + texto livre no meio do questionario V1
    check('A "Oi, quero agendar" -> HTTP 200', post(A, text='Oi, quero agendar') == 200)
    ticks()
    say('A estado', view(A)); say('A mensagens', mine(A))
    check('A abertura composta recebe a 1a pergunta', len(mine(A)) == 1 and 'INPUT_START' in events(A), str(events(A)))
    ids_a = intakes_of(A)
    check('A abertura: exatamente 1 atendimento do remetente', len(ids_a) == 1 and ids_a == [iid(A)], str(len(ids_a)))
    check('A reentrega da abertura -> HTTP 200', redeliver() == 200)
    ticks()
    check('A reentrega da abertura: sem 2a mensagem', len(mine(A)) == 1)
    check('A reentrega da abertura: 1 atendimento, mesmo ID de antes', intakes_of(A) == ids_a and iid(A) == ids_a[0],
          '%d atendimento(s)' % len(intakes_of(A)))
    before = view(A)
    check('A "Eu gosto de manhã" -> HTTP 200', post(A, text='Eu gosto de manhã') == 200)
    ticks()
    after = view(A)
    say('A estado', after); say('A mensagens', mine(A))
    say('A ultima msg (trecho)', [t for r, k, t in sent if r == A][-1][:300])
    check('A texto livre: exatamente 1 resposta contextual', len(mine(A)) == 2 and events(A).count('TEXT_CONTEXT_V1') == 1,
          str(events(A)))
    check('A texto livre: etapa e respostas iguais', (before['stage'], before['answers']) == (after['stage'], after['answers']))
    rev = view(A)['revision']
    check('A reentrega do texto livre -> HTTP 200', redeliver() == 200)
    ticks()
    check('A reentrega do texto livre: sem mensagem nem revisao nova',
          len(mine(A)) == 2 and view(A)['revision'] == rev and events(A).count('TEXT_CONTEXT_V1') == 1)
    # A responde todo o questionario por botoes (com reentrega do 1o botao)
    tap(A, '1'); ticks(); n_a, rev = len(mine(A)), view(A)['revision']
    check('A reentrega de botao -> HTTP 200', redeliver() == 200)
    ticks()
    check('A reentrega de botao: sem mensagem nem revisao nova', len(mine(A)) == n_a and view(A)['revision'] == rev)
    for ch in ('CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', 'CONFIRM'):
        tap(A, ch); ticks()
    say('A estado final', view(A)); say('A eventos', events(A))
    check('A promovido: exatamente 1 sessao, fase OFFERED', sessions_of(A) == ['OFFERED'], str(sessions_of(A)))
    # B: abertura simples + pergunta de valor
    check('B "Oi" -> HTTP 200', post(B, text='Oi') == 200); ticks()
    check('B "Quanto custa a consulta?" -> HTTP 200', post(B, text='Quanto custa a consulta?') == 200); ticks()
    say('B estado', view(B)); say('B mensagens', mine(B)); say('B eventos', events(B))
    check('B pergunta de valor: 1a pergunta + 1 resposta contextual', len(mine(B)) == 2
          and events(B).count('TEXT_CONTEXT_V1') == 1, str(events(B)))
    # C: negacao composta nao abre questionario (comportamento conhecido, fora deste PR)
    check('C "Oi, não quero agendar" -> HTTP 200', post(C, text='Oi, não quero agendar') == 200); ticks()
    say('C estado', view(C)); say('C mensagens (conhecido: silencio, fora do PR)', mine(C))
    # D: fica aberto no meio do questionario com contexto V1 (para o rollback)
    post(D, text='Bom dia, gostaria de marcar uma consulta'); ticks()
    post(D, text='prefiro à tarde'); ticks()
    tap(D, '1'); ticks()
    say('D estado (deixado aberto)', view(D)); say('D mensagens', mine(D)); say('D eventos', events(D))
    check('D aberto com conversation V1 e sem sessao', view(D) is not None and view(D)['conversation'] is not None
          and sessions_of(D) == [])
    isolation('open', (A, B, C, D))
    no_review('open')
    # runtime nao altera estado
    try:
        with psycopg.connect(os.environ['RT_DSN'], sslmode='require') as c:
            c.execute("update nexus_v7_test.v8_intake_states set revision=revision")
        check('runtime sem UPDATE em v8_intake_states', False, 'PERMITIDO')
    except psycopg.errors.InsufficientPrivilege:
        check('runtime sem UPDATE em v8_intake_states', True, 'InsufficientPrivilege')
    finish()
elif PHASE == 'switchoff':
    assert os.environ.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED') != 'YES'
    say('interruptor V1 no worker', os.environ.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED', '(ausente)'))
    say('D antes (aberto com contexto V1)', view(D))
    check('D antes: aberto com conversation V1', view(D) is not None and view(D)['conversation'] is not None)
    rev0 = view(D)['revision']
    check('D proximo botao -> HTTP 200',
          tap(D, 'CONFIRM' if any(a['choice'] == 'CONFIRM' for a in last_prompt(D)['actions']) else '1') == 200)
    ticks()
    say('D estado', view(D)); say('D mensagens novas', mine(D))
    check('D desligado: botao anda 1 etapa e recebe 1 mensagem', len(mine(D)) == 1 and view(D)['revision'] > rev0)
    n_d, rev = len(mine(D)), view(D)['revision']
    check('D reentrega do botao -> HTTP 200', redeliver() == 200)
    ticks()
    check('D reentrega do botao: sem mensagem nem revisao nova', len(mine(D)) == n_d and view(D)['revision'] == rev)
    before = view(D)
    check('D "prefiro de manhã" (desligado) -> HTTP 200', post(D, text='prefiro de manhã') == 200); ticks()
    after = view(D)
    say('D estado depois do texto livre', after); say('D mensagens novas', mine(D))
    check('D desligado: texto livre sem mudanca e sem mensagem (= #358)', before == after and len(mine(D)) == n_d)
    for _ in range(14):
        v = view(D)
        if v is None:  # promovido: o atendimento sai da busca por remetente
            break
        acts = [a['choice'] for a in last_prompt(D)['actions']]
        tap(D, 'CONFIRM' if 'CONFIRM' in acts else acts[0]); ticks()
    say('D estado final', view(D)); say('D eventos', events(D) if iid(D) else None)
    check('D promovido apos desligar: exatamente 1 sessao, fase OFFERED', sessions_of(D) == ['OFFERED'], str(sessions_of(D)))
    check('A (promovido na fase open) segue com 1 sessao', sessions_of(A) == ['OFFERED'], str(sessions_of(A)))
    F, E = '5511900004006', '5511900004005'
    check('F "Oi, quero agendar" (desligado) -> HTTP 200', post(F, text='Oi, quero agendar') == 200); ticks()
    say('F estado', view(F)); say('F eventos', events(F) if iid(F) else None)
    check('F desligado: abertura composta sem mensagem (= #358)', mine(F) == [])
    check('E "Oi" (desligado) -> HTTP 200', post(E, text='Oi') == 200); ticks()
    say('E estado', view(E))
    check('E desligado: "Oi" abre e recebe a 1a pergunta', len(mine(E)) == 1)
    isolation('switchoff', (D, E, F))
    no_review('switchoff')
    finish()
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
