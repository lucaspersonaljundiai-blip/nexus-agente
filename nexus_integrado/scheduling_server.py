"""Authenticated loopback API for fictitious durable scheduling. No external writes."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.integrity import LocalIntegrityError


def _unique_json_fields(pairs):
    """Reject duplicate JSON keys at every depth before tenant/action routing."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Campo JSON duplicado')
        result[key] = value
    return result


def _reject_nonfinite_json(value):
    raise ValueError('Número JSON não finito')


def _decode_request_json(raw):
    """Strict JSON object for offline scheduler; never accept ambiguous fields."""
    payload = json.loads(raw.decode('utf-8'),
                         object_pairs_hook=_unique_json_fields,
                         parse_constant=_reject_nonfinite_json)
    if type(payload) is not dict:
        raise ValueError('Objeto JSON obrigatório')
    return payload


def make_handler(service, access, clock=lambda: datetime.now(timezone.utc)):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def reply(self, data, status=200, mime='application/json; charset=utf-8'):
            body=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
            self.send_response(status)
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def same_site(self):
            hosts=[f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}']
            # Never choose the first of two Host/Origin headers: reverse
            # proxies and HTTP parsers can disagree on the authoritative one.
            if len(self.headers.get_all('Host', [])) != 1 or len(self.headers.get_all('Origin', [])) > 1:
                return False
            host=self.headers.get('Host')
            origin=self.headers.get('Origin')
            return host in hosts and (origin is None or origin == 'http://'+host)

        def do_GET(self):
            if not self.same_site(): return self.reply({'error':'Origem bloqueada'},403)
            assets={'/':('index.html','text/html; charset=utf-8'),
                    '/assets/app.js':('app.js','text/javascript; charset=utf-8'),
                    '/assets/app.css':('app.css','text/css; charset=utf-8')}
            if self.path in assets:
                name,mime=assets[self.path]
                return self.reply((Path(__file__).parent/'scheduling_ui'/name).read_bytes(),mime=mime)
            if self.path!='/healthz': return self.reply({'error':'Rota inexistente'},404)
            self.reply({'status':'local_pilot','production_ready':False,'google_written':False})

        def do_POST(self):
            if not self.same_site(): return self.reply({'error':'Origem bloqueada'},403)
            # Reject ambiguous HTTP framing and authentication; always treat
            # Transfer-Encoding as forbidden, even if the header value is empty.
            if (any(len(self.headers.get_all(name, [])) > 1 for name in
                    ('Authorization', 'Content-Type', 'Content-Length'))
                    or self.headers.get_all('Transfer-Encoding', [])):
                return self.reply({'error':'Cabeçalhos ambíguos'},400)
            route=urlsplit(self.path)
            if route.query or route.path not in {'/api/begin','/api/filters','/api/options','/api/click','/api/decline','/api/cancel','/api/cascade','/api/retry_vacancy','/api/outbox_status','/api/outbox_claim',
                '/api/outbox_ack','/api/outbox_preflight','/api/outbox_release','/api/integrity',
                '/api/safety_status','/api/safety_history','/api/safety_pause','/api/safety_resume',
                '/api/safety_held_handoffs','/api/safety_discard_handoff',
                '/api/incident_queue','/api/incident_ack','/api/incident_audit'}:
                return self.reply({'error':'Rota inexistente'},404)
            auth=self.headers.get('Authorization','')
            token=auth[7:] if auth.startswith('Bearer ') else None
            identity=access.authenticate(token,now=clock()) if token else None
            if identity is None:return self.reply({'error':'Autenticação necessária'},401)
            if self.headers.get('Content-Type','').split(';')[0].strip()!='application/json':
                return self.reply({'error':'Envie JSON'},415)
            # Transfer-Encoding is already refused above, before reading.
            try:
                size=int(self.headers.get('Content-Length',''))
                if not 0<size<=4096:return self.reply({'error':'Tamanho inválido'},413)
                payload=_decode_request_json(self.rfile.read(size))
                # A token can expire or be revoked while the request body is
                # being read. Revalidate the exact clinic, role and credential
                # immediately before any action reaches SchedulingService.
                execution_now=clock()
                current=access.authenticate(token,now=execution_now)
                if current != identity:
                    return self.reply({'error':'Autenticação necessária'},401)
                result=service.execute(current,route.path.rsplit('/',1)[1],payload,
                                       now=execution_now)
            except PermissionError:return self.reply({'error':'Permissão insuficiente'},403)
            except LookupError:return self.reply({'error':'Registro indisponível'},404)
            except CalendarReadOnlyError:return self.reply({'error':'Agenda indisponível; nenhuma confirmação'},503)
            except LocalIntegrityError:return self.reply({'error':'Inconsistência local; confirmação bloqueada para revisão'},503)
            except sqlite3.Error:return self.reply({'error':'Banco indisponível; consulte o estado antes de repetir'},503)
            except (ValueError,TypeError):return self.reply({'error':'Dados inválidos'},400)
            self.reply(result)

        def log_message(self,*args):pass
    return Handler


def serve(service, access, port=8767):
    server=ThreadingHTTPServer(('127.0.0.1',port),make_handler(service,access))
    try: server.serve_forever()
    finally: server.server_close()
