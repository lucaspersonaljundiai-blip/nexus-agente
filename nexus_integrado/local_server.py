"""Servidor SOMENTE LEITURA, vinculado a 127.0.0.1. Demonstração local, sem autenticação.

NÃO expor publicamente, fazer port forwarding ou alimentar com dados de pacientes.
"""
from __future__ import annotations
import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from zoneinfo import ZoneInfo
from nexus_adaptacao.persistence import NexusStore

HTML = Path(__file__).resolve().parent / 'painel_local_atualizavel.html'
TZ = ZoneInfo('America/Sao_Paulo')


def make_handler(store: NexusStore, clinic_id: str):
    """O escopo de clínica é FIXO no servidor; querystring não escolhe outra clínica."""
    if not clinic_id:
        raise ValueError('É obrigatório identificar a clínica no servidor')

    class DemoHandler(BaseHTTPRequestHandler):
        server_version = 'NEXUS-LocalDemo/1.0'
        sys_version = ''

        def _headers(self, status, content_type, size=0):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(size))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'none'")
            self.end_headers()

        def _send(self, data, *, status=200, content_type='application/json; charset=utf-8'):
            payload = (data if isinstance(data,bytes)
                       else json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8'))
            self._headers(status, content_type, len(payload))
            self.wfile.write(payload)

        def _allowed_host(self):
            host = self.headers.get('Host', '')
            return host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

        def do_GET(self):
            if not self._allowed_host():
                return self._send({'error':'Host não permitido'},status=403)
            parsed=urlsplit(self.path)
            if parsed.path=='/':
                return self._send(HTML.read_bytes(),content_type='text/html; charset=utf-8')
            if parsed.path=='/healthz':
                return self._send({'status':'demo_local','clinic_id':clinic_id,'google_sync':False})
            if parsed.path=='/api/meta':
                return self._send({'clinic_id':clinic_id,'specialties':store.specialties(clinic_id=clinic_id),
                                   'demo_only':True,'refresh_seconds':10})
            if parsed.path=='/api/report':
                params=parse_qs(parsed.query)
                try:
                    days=int(params.get('days',['30'])[0])
                    if days not in (7,14,30):
                        raise ValueError('Período inválido')
                    specialty=params.get('specialty',[None])[0]
                    if specialty=='todas':
                        specialty=None
                    if specialty and specialty not in store.specialties(clinic_id=clinic_id):
                        raise ValueError('Especialidade não encontrada nesta clínica')
                    report=store.report(clinic_id=clinic_id,end=datetime.now(TZ),days=days,specialty=specialty)
                except (ValueError,OverflowError):
                    return self._send({'error':'Filtro inválido'},status=400)
                return self._send(report)
            return self._send({'error':'Rota inexistente'},status=404)

        def do_POST(self):
            if not self._allowed_host():
                return self._send({'error':'Host não permitido'},status=403)
            return self._send({'error':'Somente leitura: escrita HTTP desabilitada'},status=405)

        def do_PUT(self):
            return self.do_POST()

        def do_DELETE(self):
            return self.do_POST()

        def log_message(self, fmt, *args):
            # Não registra URLs/consultas no terminal.
            return

    return DemoHandler


def main():
    parser=argparse.ArgumentParser(description='Painel NEXUS para teste LOCAL apenas')
    parser.add_argument('--db',default='nexus_demo.sqlite')
    parser.add_argument('--clinic',required=True)
    parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args()
    if not (1 <= args.port <= 65535):
        parser.error('Porta inválida')
    store=NexusStore(args.db)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),make_handler(store,args.clinic))
    print(f'PAINEL FICTÍCIO LOCAL: http://127.0.0.1:{server.server_port}/')
    print('Este servidor NÃO tem login. Não exponha à internet nem use dados reais.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('Encerrado')
    finally:
        server.server_close()

if __name__=='__main__':
    main()
