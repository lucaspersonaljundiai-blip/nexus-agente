"""Authenticated loopback API for fictitious durable scheduling. No external writes."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.integrity import LocalIntegrityError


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
            return self.headers.get('Host') in hosts and self.headers.get('Origin') in [None]+['http://'+h for h in hosts]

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
            route=urlsplit(self.path)
            if route.query or route.path not in {'/api/begin','/api/filters','/api/options','/api/click','/api/decline','/api/cancel','/api/cascade','/api/retry_vacancy','/api/outbox_status','/api/outbox_claim',
                '/api/outbox_ack','/api/outbox_preflight','/api/outbox_release','/api/integrity',
                '/api/safety_status','/api/safety_history','/api/safety_pause','/api/safety_resume',
                '/api/safety_held_handoffs','/api/safety_discard_handoff',
                '/api/incident_queue','/api/incident_ack','/api/incident_audit'}:
                return self.reply({'error':'Rota inexistente'},404)
            auth=self.headers.get('Authorization','')
            identity=access.authenticate(auth[7:],now=clock()) if auth.startswith('Bearer ') else None
            if identity is None:return self.reply({'error':'Autenticação necessária'},401)
            if self.headers.get('Content-Type','').split(';')[0].strip()!='application/json':
                return self.reply({'error':'Envie JSON'},415)
            if self.headers.get('Transfer-Encoding'):
                return self.reply({'error':'Formato não permitido'},400)
            try:
                size=int(self.headers.get('Content-Length',''))
                if not 0<size<=4096:return self.reply({'error':'Tamanho inválido'},413)
                payload=json.loads(self.rfile.read(size).decode('utf-8'))
                result=service.execute(identity,route.path.rsplit('/',1)[1],payload,now=clock())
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
