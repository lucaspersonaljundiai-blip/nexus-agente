"""API do briefing + painel NEXUS em ambiente LOCAL, com pacientes FICTÍCIOS.

Nunca expor a rede: usa 127.0.0.1, sem HTTPS, sem isolamento de profissional,
sem criptografia do banco ou autenticação suficiente para produção.
Google Agenda e WhatsApp NÃO estão conectados. O servidor NÃO envia mensagens.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.patient_history import HistoryPrincipal, PatientHistoryStore
from nexus_adaptacao.briefing_view import build_briefing_view

HTML = Path(__file__).resolve().parent / 'painel_briefing_local.html'
DEMO_NAMES = {'maria_demo': 'Maria Oliveira', 'joao_demo': 'João Ferreira'}


def make_handler(store: PatientHistoryStore, access: AccessStore):
    class BriefingHandler(BaseHTTPRequestHandler):
        server_version = 'NEXUS-BriefingLocal/0.1'
        sys_version = ''

        def _response(self, data, status=200, mime='application/json; charset=utf-8'):
            body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False,
                allow_nan=False, separators=(',', ':')).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store, private, max-age=0')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'")
            if status == 401:
                self.send_header('WWW-Authenticate', 'Bearer realm="nexus-demo"')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _same_site(self):
            port = self.server.server_port
            valid_hosts = (f'127.0.0.1:{port}', f'localhost:{port}')
            origin = self.headers.get('Origin')
            return (self.headers.get('Host') in valid_hosts and
                (origin is None or origin in (f'http://{valid_hosts[0]}', f'http://{valid_hosts[1]}')))

        def _principal(self):
            auth = self.headers.get('Authorization', '')
            if not auth.startswith('Bearer ') or auth.count(' ') != 1:
                return None, 401
            identity = access.authenticate(auth[7:])
            if identity is None:
                return None, 401
            # Na DEMONSTRAÇÃO, clinic_admin tem a permissão de clínico.
            # Produção precisa de papel de médico e ACL por profissional/paciente.
            if identity.role != 'clinic_admin':
                return None, 403
            return HistoryPrincipal(identity.clinic_id, 'clinician'), 200

        def do_GET(self):
            if not self._same_site():
                return self._response({'error': 'Origem bloqueada'}, 403)
            path = urlsplit(self.path)
            if path.path == '/' and not path.query:
                return self._response(HTML.read_bytes(), mime='text/html; charset=utf-8')
            if path.path == '/healthz' and not path.query:
                return self._response({'status': 'demo_local', 'whatsapp_connected': False,
                    'google_connected': False, 'production_ready': False})
            if path.path not in ('/api/appointments', '/api/briefing'):
                return self._response({'error': 'Rota inexistente'}, 404)
            p, status = self._principal()
            if not p:
                return self._response({'error':'Autenticação ou permissão necessária'}, status)
            qs = parse_qs(path.query, keep_blank_values=True)
            if path.path == '/api/appointments':
                if qs:
                    return self._response({'error':'Parâmetro não permitido'},400)
                result=store.scheduled_consultations(p)
                for r in result:
                    r['nome_exemplo'] = DEMO_NAMES.get(r['patient_ref'], 'Paciente fictício')
                return self._response({'consultas':result, 'demo_only': True})
            if set(qs) != {'appointment_ref'} or len(qs['appointment_ref']) != 1:
                return self._response({'error':'Consulta obrigatória'},400)
            try:
                view=build_briefing_view(store,p,qs['appointment_ref'][0])
                pat=store.briefing(p,appointment_ref=qs['appointment_ref'][0])['patient_ref']
            except (LookupError, ValueError):
                return self._response({'error':'Consulta não encontrada'},404)
            view['nome_exemplo']=DEMO_NAMES.get(pat,'Paciente fictício')
            return self._response(view)

        def do_POST(self):
            if not self._same_site():
                return self._response({'error': 'Origem bloqueada'},403)
            path = urlsplit(self.path)
            if path.path not in ('/api/observations','/api/prontuario') or path.query:
                return self._response({'error':'Rota inexistente'},404)
            p,status=self._principal()
            if not p:
                return self._response({'error':'Autenticação ou permissão necessária'},status)
            if self.headers.get('Content-Type','').split(';')[0].strip().lower() != 'application/json':
                return self._response({'error':'Envie JSON'},415)
            try:
                length=int(self.headers.get('Content-Length',''))
            except ValueError:
                return self._response({'error':'Tamanho obrigatório'},411)
            if not 1 <= length <= 2048:
                return self._response({'error':'Tamanho inválido'},413)
            try:
                data=json.loads(self.rfile.read(length).decode('utf-8'))
                if not isinstance(data,dict) or set(data) != {'appointment_ref','content'}:
                    raise ValueError('Campos inválidos')
                # Ambas as rotas só aceitam um clínico autenticado na
                # DEMONSTRAÇÃO LOCAL. Conteúdo nunca vai ao WhatsApp.
                # O prontuário é uma sequência de notas, não uma ficha
                # regulatória pronta para pacientes reais.
                record_note = path.path == '/api/prontuario'
                store.record_context(p, entry_ref=('prontuario_' if record_note else 'nota_')+uuid4().hex,
                    appointment_ref=data['appointment_ref'],
                    occurred_at=datetime.now(timezone.utc),
                    kind='nota_prontuario' if record_note else 'observacao_retorno',
                    content=data['content'],source='profissional')
            except (ValueError, TypeError, LookupError):
                return self._response({'error':'Observação ou consulta inválida'},400)
            return self._response({'salvo':True,'demo_only':True},201)

        def do_PUT(self): return self._response({'error':'Método não permitido'},405)
        def do_PATCH(self): return self._response({'error':'Método não permitido'},405)
        def do_DELETE(self): return self._response({'error':'Método não permitido'},405)
        def do_OPTIONS(self): return self._response({'error':'Método não permitido'},405)
        def log_message(self,fmt,*args):
            # Não registrar token, endereço com identificação nem observação.
            return
    return BriefingHandler


def main():
    parser=argparse.ArgumentParser(description='NEXUS briefing local (dados 100% fictícios)')
    parser.add_argument('--db',default='nexus_briefing_demo.sqlite')
    parser.add_argument('--auth-db',default='nexus_briefing_auth.sqlite')
    parser.add_argument('--port',default=8766,type=int)
    args=parser.parse_args()
    if not (1 <= args.port <= 65535): parser.error('Porta inválida')
    server=ThreadingHTTPServer(('127.0.0.1',args.port),
        make_handler(PatientHistoryStore(args.db),AccessStore(args.auth_db)))
    print(f'NEXUS briefing DEMO: http://127.0.0.1:{server.server_port}/')
    print('Somente dados fictícios. Não expor este servidor à internet.')
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__':main()
