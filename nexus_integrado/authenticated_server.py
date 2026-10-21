"""Painel local com credencial POR CLÍNICA e API SOMENTE LEITURA.

Demonstração em loopback, sem HTTPS. NUNCA expor na internet, instalar numa
clínica ou alimentar com dados pessoais/saúde. Autenticação local demonstrativa.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.persistence import NexusStore

HTML = Path(__file__).resolve().parent / 'painel_autenticado_local.html'
TZ = ZoneInfo('America/Sao_Paulo')


def make_handler(store: NexusStore, access: AccessStore):
    class AuthenticatedDemoHandler(BaseHTTPRequestHandler):
        server_version='NEXUS-AuthLocalDemo/1.0'
        sys_version=''

        def _headers(self,status,kind,length):
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(length))
            self.send_header('Cache-Control','no-store, private, max-age=0')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
            self.send_header('Content-Security-Policy',
                  "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            if status==401:
                self.send_header('WWW-Authenticate','Bearer realm="nexus-local-demo"')
            self.end_headers()

        def _send(self,obj,status=200,kind='application/json; charset=utf-8'):
            payload = obj if isinstance(obj,bytes) else json.dumps(
                obj,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
            self._headers(status,kind,len(payload))
            try:self.wfile.write(payload)
            except (BrokenPipeError,ConnectionResetError):pass

        def _trusted_host(self):
            # Duplicate Host headers must never select a different virtual
            # host depending on which HTTP layer reads the request first.
            if len(self.headers.get_all('Host',[])) != 1:
                return False
            host=self.headers.get('Host','')
            allowed=(f'127.0.0.1:{self.server.server_port}',
                     f'localhost:{self.server.server_port}')
            return host in allowed

        def _trusted_origin(self):
            # Do not accept an ambiguous Origin from an untrusted header list.
            if len(self.headers.get_all('Origin',[])) > 1:
                return False
            origin=self.headers.get('Origin')
            if origin is None:
                return True
            port=self.server.server_port
            return origin in (f'http://127.0.0.1:{port}',f'http://localhost:{port}')

        def _identity(self):
            if len(self.headers.get_all('Authorization',[])) != 1:
                return None
            auth=self.headers.get('Authorization','')
            # Um único cabeçalho Bearer, sem credencial em URL/cookie.
            if not auth.startswith('Bearer ') or auth.count(' ')!=1:
                return None
            return access.authenticate(auth[7:])

        def do_GET(self):
            if not self._trusted_host() or not self._trusted_origin():
                return self._send({'error':'Origem não permitida'},403)
            parsed=urlsplit(self.path)
            if parsed.path=='/' and not parsed.query:
                return self._send(HTML.read_bytes(),kind='text/html; charset=utf-8')
            if parsed.path=='/healthz' and not parsed.query:
                return self._send({'status':'demo_local','google_sync':False,'write_enabled':False})
            if parsed.path not in ('/api/meta','/api/report','/api/whoami'):
                return self._send({'error':'Rota inexistente'},404)
            identity=self._identity()
            if identity is None:
                return self._send({'error':'Autenticação necessária'},401)
            params=parse_qs(parsed.query,keep_blank_values=True)
            if ('clinic' in params or 'clinic_id' in params or
                any(len(v)!=1 for v in params.values()) or
                any(key not in (('days','specialty') if parsed.path=='/api/report' else ()) for key in params)):
                return self._send({'error':'Filtro não permitido'},403)
            clinic_id=identity.clinic_id  # NUNCA vem de query ou corpo da requisição
            if parsed.path=='/api/whoami':
                return self._send({'clinic_id':clinic_id,'role':identity.role,
                        'expires_at':identity.expires_at.isoformat(),'demo_only':True})
            if parsed.path=='/api/meta':
                return self._send({'clinic_id':clinic_id,
                        'specialties':store.specialties(clinic_id=clinic_id),
                        'role':identity.role,'demo_only':True,'refresh_seconds':10})
            try:
                days=int(params.get('days',['30'])[0])
                if days not in (7,14,30): raise ValueError('dias')
                specialty=params.get('specialty',[None])[0]
                if specialty=='todas': specialty=None
                if specialty is not None and specialty not in store.specialties(clinic_id=clinic_id):
                    raise ValueError('especialidade')
                report=store.report(clinic_id=clinic_id,end=datetime.now(TZ),
                                    days=days,specialty=specialty)
            except (ValueError,OverflowError):
                return self._send({'error':'Filtro inválido'},400)
            return self._send(report)

        def do_POST(self):
            if not self._trusted_host() or not self._trusted_origin():
                return self._send({'error':'Origem não permitida'},403)
            return self._send({'error':'Somente leitura'},405)

        def do_PUT(self):return self.do_POST()
        def do_PATCH(self):return self.do_POST()
        def do_DELETE(self):return self.do_POST()
        def do_OPTIONS(self):return self.do_POST()

        def log_message(self,fmt,*args):
            # Não registrar tokens, caminhos de URLs nem informações de pacientes.
            return

    return AuthenticatedDemoHandler


def main():
    parser=argparse.ArgumentParser(description='NEXUS acesso protegido LOCAL (dados fictícios)')
    parser.add_argument('--db',default='nexus_demo.sqlite')
    parser.add_argument('--auth-db',default='nexus_acesso_local.sqlite')
    parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args()
    if not (1<=args.port<=65535): parser.error('Porta inválida')
    store=NexusStore(args.db)
    access=AccessStore(args.auth_db)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),make_handler(store,access))
    print('NEXUS — Painel local autenticado: http://127.0.0.1:%d/' % server.server_port)
    print('Sem autenticação de produção, HTTPS ou sincronização. Apenas dados fictícios.')
    try:server.serve_forever()
    except KeyboardInterrupt: pass
    finally:server.server_close()


if __name__=='__main__': main()
