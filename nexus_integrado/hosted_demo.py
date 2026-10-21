"""Public, immutable fictional demo. No database, credentials or external calls.

This deployment adapter deliberately does not import the local demo servers.
It is not a clinical backend and must never accept patient data.
"""
import json
from pathlib import Path
from hosted_demo_contract import validate_fictional_fixture, build_fictional_overview
from hosted_demo_journey import build_journey_routes

ROOT = Path(__file__).resolve().parent
# Fail at boot, rather than ever serve a fixture containing an extra personal
# field, a live calendar identifier, or a newly enabled mutation flag.
FIXTURE = validate_fictional_fixture(
    json.loads((ROOT / 'NEXUS_Demo_Rodada4_2026-10-21.json').read_text()))
DEMO = json.dumps(FIXTURE, ensure_ascii=False).encode()
OVERVIEW = json.dumps(build_fictional_overview(FIXTURE),
                      ensure_ascii=False).encode()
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
<p><a href="/simulacao">Experimentar escolhas fictícias por cliques</a> · <a href="/api/demo">Dados fictícios</a> · <a href="/api/overview">Ver cinco frentes</a> · <a href="/healthz">Verificar funcionamento</a></p></section>
<section><h2>As cinco frentes do NEXUS</h2>
<p><strong>Segurança:</strong> ambiente somente de leitura, com dados sintéticos.</p>
<p><strong>Atendimento:</strong> horários e enquetes fictícios, sem marcação.</p>
<p><strong>Integrações:</strong> Google Agenda e WhatsApp ainda não conectados.</p>
<p><strong>Cobrança:</strong> simulação por clínica e pacientes únicos, sem faturas.</p>
<p><strong>Captação:</strong> nenhum cliente real foi contatado.</p></section>
<section><h2>Integrações pendentes</h2><p>Google Agenda e WhatsApp ainda não estão conectados.
Nenhuma consulta é marcada, mensagem enviada ou cobrança emitida.</p></section>
<footer>Somente leitura · Sem cadastro · Sem dados de pacientes</footer></main></html>'''.encode()
CSS = '''*{box-sizing:border-box}
body{margin:0;background:#f4f7fb;color:#183047;font:17px/1.6 system-ui,sans-serif}
main{width:100%;max-width:808px;margin:clamp(26px,6vw,64px) auto;padding:0 clamp(16px,4vw,24px)}
h1{font-size:clamp(27px,6vw,44px);line-height:1.2;overflow-wrap:break-word;margin:12px 0 24px}
h2{font-size:clamp(19px,3.5vw,22px);line-height:1.3}
section{background:white;padding:clamp(18px,4vw,28px);margin:20px 0;border:1px solid #dce5ee;border-radius:16px}
section ul{list-style:none;padding:0;margin:20px 0 0;display:grid;gap:12px}
section li{margin:0}
section li a{display:block;min-height:48px;padding:12px 16px;border:1px solid #c8dce9;border-radius:12px;background:#eef5fa;text-decoration:none;font-weight:600;overflow-wrap:anywhere}
section li a:hover{background:#dfeef8}
section li a:focus-visible{outline:3px solid #075e9e;outline-offset:3px}
.badge{color:#12665b;font-size:12px;line-height:1.5;letter-spacing:0.11em}
a{color:#075e9e}
footer{font-size:14px;color:#536576;padding-bottom:22px}
@media(max-width:420px){body{font-size:16px}section{margin:16px 0}}
'''.encode('utf-8')
ROUTES = {'/': ('text/html; charset=utf-8', PAGE),
          '/style.css': ('text/css; charset=utf-8', CSS),
          '/healthz': ('application/json', HEALTH),
          '/api/demo': ('application/json; charset=utf-8', DEMO),
          '/api/overview': ('application/json; charset=utf-8', OVERVIEW),
          '/robots.txt': ('text/plain', b'User-agent: *\nDisallow: /\n'),
          **build_journey_routes()}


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
