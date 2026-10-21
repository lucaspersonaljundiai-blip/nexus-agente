"""Public, immutable fictional demo. No database, credentials or external calls.

This deployment adapter deliberately does not import the local demo servers.
It is not a clinical backend and must never accept patient data.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIXTURE = json.loads((ROOT / 'NEXUS_Demo_Rodada4_2026-10-21.json').read_text())
for key in ('messages_sent', 'google_events_written', 'patients_confirmed',
            'real_leads_contacted', 'invoices_issued', 'external_api_calls'):
    if FIXTURE.get(key) != 0:
        raise RuntimeError('Only the fictional, zero-side-effect fixture is allowed')
DEMO = json.dumps(FIXTURE, ensure_ascii=False).encode()
HEALTH = json.dumps({'status': 'ok', 'mode': 'fictional_readonly_demo',
                     'google_connected': False, 'whatsapp_connected': False,
                     'writes_enabled': False, 'production_ready': False}).encode()
PAGE = '''<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Assistente NEXUS — demonstração</title><link rel="stylesheet" href="/style.css">
<main><p class="badge">AMBIENTE DE DEMONSTRAÇÃO</p>
<h1>Assistente NEXUS</h1><p>Para clínicas de atendimento especializado.</p>
<section><h2>Hospedagem de testes</h2><p>Esta página demonstra a publicação do NEXUS.
Todos os exemplos são fictícios. Não há atendimento de pacientes neste ambiente.</p></section>
<section><h2>O que está disponível</h2><p>Resultado da simulação de agenda, seleção
de horário e briefing restrito a motivo da consulta, primeira consulta ou retorno e exames.</p>
<p><a href="/api/demo">Ver resultado da simulação</a> · <a href="/healthz">Verificar funcionamento</a></p></section>
<section><h2>Integrações pendentes</h2><p>Google Agenda e WhatsApp ainda não estão conectados.
Nenhuma consulta é marcada, mensagem enviada ou cobrança emitida.</p></section>
<footer>Somente leitura · Sem cadastro · Sem dados de pacientes</footer></main></html>'''.encode()
CSS = b'body{margin:0;background:#f4f7fb;color:#183047;font:17px/1.6 system-ui,sans-serif}main{max-width:760px;margin:64px auto;padding:0 24px}h1{font-size:44px;margin:8px 0}h2{font-size:22px}section{background:white;padding:20px 28px;margin:20px 0;border:1px solid #dce5ee;border-radius:16px}.badge{color:#12665b;font-size:13px;letter-spacing:2px}a{color:#075e9e}footer{font-size:14px;color:#536576}'
ROUTES = {'/': ('text/html; charset=utf-8', PAGE),
          '/style.css': ('text/css; charset=utf-8', CSS),
          '/healthz': ('application/json', HEALTH),
          '/api/demo': ('application/json; charset=utf-8', DEMO),
          '/robots.txt': ('text/plain', b'User-agent: *\nDisallow: /\n')}


def application(environ, start_response):
    method = environ.get('REQUEST_METHOD', '')
    status = '200 OK'
    extra = []
    if method not in ('GET', 'HEAD'):
        status, kind, body = '405 Method Not Allowed', 'application/json', b'{"error":"read_only"}'
        extra = [('Allow', 'GET, HEAD')]
    elif environ.get('QUERY_STRING'):
        status, kind, body = '400 Bad Request', 'application/json', b'{"error":"parameters_not_accepted"}'
    elif environ.get('PATH_INFO', '') not in ROUTES:
        status, kind, body = '404 Not Found', 'application/json', b'{"error":"not_found"}'
    else:
        kind, body = ROUTES[environ['PATH_INFO']]
    headers = [('Content-Type', kind), ('Content-Length', str(len(body))),
               ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
               ('X-Frame-Options', 'DENY'), ('Referrer-Policy', 'no-referrer'),
               ('X-Robots-Tag', 'noindex, nofollow'),
               ('Content-Security-Policy', "default-src 'none'; style-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
               ('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')]
    start_response(status, headers + extra)
    return [] if method == 'HEAD' else [body]
