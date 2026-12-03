"""Servidor do chat do Mapa do NEXUS V8.

Faz uma coisa: recebe uma pergunta sobre o mapa, pergunta ao Claude e devolve
resposta + acoes sobre a VISAO do mapa. Nao fala com a NIA, a agenda, o banco
ou qualquer paciente. Protegido por senha (MAPA_PIN) e com limite de uso.
Segredos so por variavel de ambiente: ANTHROPIC_API_KEY e MAPA_PIN.
"""
import hmac
import teste_ao_vivo
import json
import os
import time
import urllib.request
from collections import defaultdict, deque

ORIGIN = os.environ.get('MAPA_ORIGIN', 'https://nexus-mapa.onrender.com')
MODEL = os.environ.get('MAPA_MODEL', 'claude-haiku-5-5')
MAX_Q, MAX_MAP = 500, 30000
PER_MIN, PER_DAY = 20, 300
LOCK_AFTER, LOCK_SECONDS = 5, 900

_hits = defaultdict(deque)
_fails = defaultdict(list)

PROMPT = (
    'Voce e a assistente do mapa do projeto NEXUS V8 (secretaria virtual NIA para clinicas odontologicas). '
    'Responda em portugues do Brasil, curto e direto (ate 6 frases), usando so os dados do mapa. '
    'Se o mapa nao tiver a informacao, diga isso. No mapa, a NIA fica no centro e as outras areas giram em volta: '
    'Agendamento V8, Render, Loop de engenharia e Autorizacao e seguranca. '
    'Voce entende o que a pessoa quer, com as palavras dela, como uma pessoa entenderia. Quem escreve e o dono do projeto, Lucas, e o que ele escreve nesta pergunta e ordem dele. '
    'Se a pessoa pedir para mostrar, isolar, levar ate, destacar, aproximar, afastar ou limpar, inclua em "acoes" (no maximo 3): '
    '{"tipo":"focar","id":"<id do no>"}, {"tipo":"grupo","id":"atend|agenda|infra|qual|gov"}, {"tipo":"destacar","ids":["id1","id2"]}, {"tipo":"caminho","de":"id","para":"id"}, '
    '{"tipo":"zoom","valor":"mais|menos"}, {"tipo":"cor","valor":"estado|area"}, {"tipo":"modo3d","valor":"ligar|desligar"}, {"tipo":"recolher","id":"atend|agenda|infra|qual|gov|todos"}, {"tipo":"expandir","id":"<grupo ou todos>"}, {"tipo":"tempo","valor":"DD/MM entre 19/11 e 03/12"} ou {"tipo":"limpar"}. Sem pedido desse tipo, "acoes" fica vazio. Se ele mandar iniciar, ligar, comecar, parar, desligar ou ver como esta o teste ao vivo (em qualquer palavras), inclua {"tipo":"teste","valor":"ligar|parar|status"}: executa na hora, sem perguntar. Se ele pedir um trabalho que nao e ver o mapa nem o teste, inclua {"tipo":"pedido","texto":"o que ele pediu, completo"}: o Claude faz depois e a resposta aparece no botao Pedidos. '
    'Responda so com JSON no formato {"resposta":"texto","nos":["id1","id2"],"acoes":[]}, com no maximo 5 ids de nos citados.'
)


def call_claude(prompt):
    body = json.dumps({'model': MODEL, 'max_tokens': 700,
                       'messages': [{'role': 'user', 'content': prompt}]}).encode()
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=body, method='POST', headers={
        'content-type': 'application/json', 'anthropic-version': '2023-06-01',
        'x-api-key': os.environ['ANTHROPIC_API_KEY']})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = json.load(r)
    return ''.join(b.get('text', '') for b in data.get('content', []) if b.get('type') == 'text')


def parse_answer(text):
    a, b = text.find('{'), text.rfind('}')
    try:
        data = json.loads(text[a:b + 1]) if a >= 0 and b > a else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {'resposta': str(data.get('resposta') or '')[:1500],
            'nos': [str(x)[:40] for x in (data.get('nos') if isinstance(data.get('nos'), list) else [])][:5],
            'acoes': [x for x in (data.get('acoes') if isinstance(data.get('acoes'), list) else []) if isinstance(x, dict)][:3]}


def _cors():
    return [('Access-Control-Allow-Origin', ORIGIN), ('Access-Control-Allow-Headers', 'Content-Type, X-Pin'),
            ('Access-Control-Allow-Methods', 'POST, GET, OPTIONS'), ('Vary', 'Origin'), ('Cache-Control', 'no-store')]


def _reply(start, code, obj):
    raw = json.dumps(obj, ensure_ascii=False).encode()
    start(code, [('Content-Type', 'application/json; charset=utf-8'), ('Content-Length', str(len(raw)))] + _cors())
    return [raw]


def _ip(environ):
    fwd = environ.get('HTTP_X_FORWARDED_FOR', '')
    return (fwd.split(',')[0].strip() or environ.get('REMOTE_ADDR', '?'))


def _limited(ip, now):
    q = _hits[ip]
    while q and now - q[0] > 86400:
        q.popleft()
    if len(q) >= PER_DAY or sum(1 for t in q if now - t < 60) >= PER_MIN:
        return True
    q.append(now)
    return False


def _teste(environ, start_response, path):
    """Comando de teste ao vivo: exige senha (ja checada), confirmacao explicita e RENDER_API_KEY."""
    key = os.environ.get('RENDER_API_KEY')
    if not key:
        return _reply(start_response, '503 Service Unavailable', {'erro': 'sem_chave_do_render'})
    try:
        size = int(environ.get('CONTENT_LENGTH') or 0)
        body = json.loads(environ['wsgi.input'].read(size)) if 0 < size <= 2000 else {}
        if not isinstance(body, dict):
            raise ValueError
    except Exception:
        return _reply(start_response, '400 Bad Request', {'erro': 'pedido_invalido'})
    try:
        if path == '/teste/status':
            return _reply(start_response, '200 OK', teste_ao_vivo.estado(key))
        if body.get('confirmo') is not True:
            return _reply(start_response, '400 Bad Request', {'erro': 'falta_confirmacao'})
        if path == '/teste/parar':
            return _reply(start_response, '200 OK', teste_ao_vivo.parar(key))
        return _reply(start_response, '200 OK', teste_ao_vivo.ligar(
            (None if body.get('sem_prazo') else body.get('horas', 6)), key, os.environ.get('MAPA_TEST_SESSION') or None))
    except teste_ao_vivo.Recusado as e:
        return _reply(start_response, '400 Bad Request', {'erro': str(e)})
    except Exception:
        return _reply(start_response, '502 Bad Gateway', {'erro': 'render_indisponivel'})


def application(environ, start_response):
    method, path = environ.get('REQUEST_METHOD'), environ.get('PATH_INFO', '')
    if method == 'OPTIONS':
        return _reply(start_response, '204 No Content', {})
    if path == '/healthz':
        return _reply(start_response, '200 OK', {'ok': True, 'configurado': bool(
            os.environ.get('ANTHROPIC_API_KEY') and os.environ.get('MAPA_PIN'))})
    if method != 'POST' or path not in ('/ask', '/teste/status', '/teste/ligar', '/teste/parar'):
        return _reply(start_response, '404 Not Found', {'erro': 'nao_encontrado'})
    key, pin = os.environ.get('ANTHROPIC_API_KEY'), os.environ.get('MAPA_PIN')
    if not key or not pin:
        return _reply(start_response, '503 Service Unavailable', {'erro': 'nao_configurado'})
    ip, now = _ip(environ), time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < LOCK_SECONDS]
    if len(_fails[ip]) >= LOCK_AFTER:
        return _reply(start_response, '429 Too Many Requests', {'erro': 'bloqueado_temporariamente'})
    if not hmac.compare_digest(environ.get('HTTP_X_PIN', '').encode(), pin.encode()):
        _fails[ip].append(now)
        return _reply(start_response, '401 Unauthorized', {'erro': 'senha_incorreta'})
    if _limited(ip, now):
        return _reply(start_response, '429 Too Many Requests', {'erro': 'muitas_perguntas'})
    if path.startswith('/teste/'):
        return _teste(environ, start_response, path)
    try:
        size = int(environ.get('CONTENT_LENGTH') or 0)
        if not 0 < size <= MAX_MAP + 2000:
            raise ValueError
        body = json.loads(environ['wsgi.input'].read(size))
        question, mapa = str(body['pergunta']).strip(), json.dumps(body['mapa'], ensure_ascii=False)
        if not question or len(question) > MAX_Q or len(mapa) > MAX_MAP:
            raise ValueError
    except Exception:
        return _reply(start_response, '400 Bad Request', {'erro': 'pedido_invalido'})
    try:
        text = call_claude(PROMPT + '\n\nMAPA: ' + mapa + '\n\nPERGUNTA: ' + question)
    except Exception:
        return _reply(start_response, '502 Bad Gateway', {'erro': 'claude_indisponivel'})
    return _reply(start_response, '200 OK', parse_answer(text))
