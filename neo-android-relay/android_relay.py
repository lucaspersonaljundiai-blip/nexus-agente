"""Fila autenticada para tarefas Android. O HTTP local deve ficar atrás de HTTPS."""
import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import sqlite3
import ssl
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4


STATES = {'concluido', 'interrompido', 'cancelado'}
MAX_BODY = 65536
WAIT_SECONDS = 25


class AndroidMailbox:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS android_jobs (
                id TEXT PRIMARY KEY, command TEXT NOT NULL, state TEXT NOT NULL,
                report TEXT, created INTEGER NOT NULL DEFAULT (unixepoch())
            )''')

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def enqueue(self, command):
        if not isinstance(command, str) or not command.strip() or len(command) > 2000:
            raise ValueError('Informe uma sequência de até 2.000 caracteres.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM android_jobs WHERE state='pendente'").fetchone():
                raise ValueError('Já existe uma ordem aguardando resposta do Android.')
            identifier = uuid4().hex
            db.execute('INSERT INTO android_jobs(id, command, state) VALUES (?, ?, ?)',
                       (identifier, command.strip(), 'pendente'))
        return self.get(identifier)

    def get(self, identifier):
        with closing(self.connect()) as db:
            row = db.execute('SELECT id, command, state, report FROM android_jobs WHERE id=?',
                             (identifier,)).fetchone()
        return dict(row) if row else None

    def pending(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT id, command FROM android_jobs WHERE state='pendente'").fetchone()
        return dict(row) if row else None

    def finish(self, identifier, state, report):
        if (not isinstance(identifier, str) or len(identifier) != 32
                or not isinstance(state, str) or state not in STATES
                or not isinstance(report, str) or not report.strip() or len(report) > 12000):
            raise ValueError('Recibo inválido.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state, report FROM android_jobs WHERE id=?', (identifier,)).fetchone()
            if row is None:
                raise ValueError('Ordem não encontrada.')
            if row['state'] != 'pendente':
                if (row['state'], row['report']) != (state, report):
                    raise ValueError('Esta ordem já tem outro resultado.')
                return
            db.execute('UPDATE android_jobs SET state=?, report=? WHERE id=?', (state, report, identifier))


def make_server(address, store, device_token, chat_token, *, tls=None, render_proxy=False, agents=None):
    host = ipaddress.ip_address(address[0])
    render_ingress = render_proxy and host.is_unspecified and os.getenv('RENDER') == 'true'
    if not render_ingress and not host.is_loopback and (
            not host.is_private or host.is_unspecified or tls is None):
        raise ValueError('Fora do loopback, use um endereço da rede privada com TLS.')
    if not all(len(token) >= 32 and token.isascii() and not any(c.isspace() for c in token)
               for token in (device_token, chat_token)) or device_token == chat_token:
        raise ValueError('Configure duas chaves distintas com pelo menos 32 caracteres.')
    changed = threading.Condition()
    device_listener = threading.BoundedSemaphore(1)
    chat_listeners = threading.BoundedSemaphore(4)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *_):
            pass

        def reply(self, status, content):
            body = json.dumps(content, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self, token):
            header = self.headers.get('Authorization', '')
            return hmac.compare_digest(header.encode('utf-8'), ('Bearer ' + token).encode('ascii'))

        def await_job(self, lookup, ready, slots):
            if not slots.acquire(blocking=False):
                self.reply(429, {'error': 'Já há uma consulta aguardando.'})
                return
            try:
                with changed:
                    changed.wait_for(lambda: ready(lookup()), timeout=WAIT_SECONDS)
                    job = lookup()
                self.reply(200, {'job': job})
            finally:
                slots.release()

        def agent_view(self):
            if not self.authorized(device_token):
                self.reply(401, {'error': 'Acesso negado.'})
                return
            if agents is None:
                self.reply(503, {'error': 'As conversas da API ainda não estão ativas na ponte.'})
                return
            query = parse_qs(urlsplit(self.path).query, max_num_fields=2)
            selected = query.get('id', [''])[0]
            previous = query.get('revision', [''])[0]
            try:
                agents.restore(selected)
            except (RuntimeError, OSError):
                self.reply(502, {'error': 'A API não respondeu à recuperação de conversas.'})
                return

            def view():
                chats = agents.snapshot()
                chosen = selected if any(chat['id'] == selected for chat in chats) else ''
                if not chosen and chats:
                    chosen = chats[0]['id']
                content = {'chats': chats, 'selected': agents.details(chosen) if chosen else None}
                content['revision'] = hashlib.sha256(json.dumps(content).encode()).hexdigest()
                return content

            if not agents.waiters.acquire(blocking=False):
                self.reply(429, {'error': 'Já há consultas aguardando.'})
                return
            try:
                with agents.changed:
                    result = view()
                    if previous == result['revision']:
                        agents.changed.wait_for(lambda: view()['revision'] != previous, timeout=WAIT_SECONDS)
                        result = view()
                self.reply(200, result)
            finally:
                agents.waiters.release()

        def do_GET(self):
            if self.path == '/health':
                self.reply(200, {'ok': True})
            elif self.path in ('/device/next', '/device/wait'):
                if not self.authorized(device_token):
                    self.reply(401, {'error': 'Acesso negado.'})
                    return
                if self.path == '/device/wait':
                    self.await_job(store.pending, bool, device_listener)
                else:
                    self.reply(200, {'job': store.pending()})
            elif self.path.split('?', 1)[0] == '/device/agents/view':
                try:
                    self.agent_view()
                except ValueError:
                    self.reply(400, {'error': 'Consulta inválida.'})
            elif self.path.startswith('/chat/jobs/'):
                if not self.authorized(chat_token):
                    self.reply(401, {'error': 'Acesso negado.'})
                    return
                identifier = self.path.removeprefix('/chat/jobs/')
                if identifier.endswith('/wait'):
                    identifier = identifier.removesuffix('/wait')
                    self.await_job(lambda: store.get(identifier),
                        lambda job: job is None or job['state'] != 'pendente', chat_listeners)
                else:
                    job = store.get(identifier)
                    self.reply(200 if job else 404, {'job': job})
            else:
                self.reply(404, {'error': 'Rota inexistente.'})

        def do_POST(self):
            token = {'/chat/jobs': chat_token, '/device/result': device_token,
                     '/device/agents/create': device_token, '/device/agents/message': device_token}.get(self.path)
            if token is None:
                self.reply(404, {'error': 'Rota inexistente.'})
                return
            if not self.authorized(token):
                self.reply(401, {'error': 'Acesso negado.'})
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if (len(lengths) != 1 or self.headers.get('Transfer-Encoding')
                        or self.headers.get_content_type() != 'application/json'
                        or not 0 < int(lengths[0]) <= MAX_BODY):
                    raise ValueError('Corpo inválido.')
                payload = json.loads(self.rfile.read(int(lengths[0])))
                if not isinstance(payload, dict):
                    raise ValueError('Corpo inválido.')
                if self.path.startswith('/device/agents/'):
                    if agents is None:
                        self.reply(503, {'error': 'As conversas da API ainda não estão ativas na ponte.'})
                        return
                    try:
                        if self.path == '/device/agents/create':
                            agents.create(payload['id'])
                        else:
                            agents.submit(payload['id'], payload['message'], payload['submission'])
                    except ValueError as invalid:
                        self.reply(400, {'error': str(invalid)})
                        return
                    except KeyError:
                        self.reply(404, {'error': 'Conversa ou campo obrigatório não encontrado.'})
                        return
                    except (RuntimeError, OSError):
                        self.reply(502, {'error': 'A API não respondeu à recuperação de conversas.'})
                        return
                    self.reply(200, {'ok': True})
                elif self.path == '/chat/jobs':
                    with changed:
                        job = store.enqueue(payload['command'])
                        changed.notify_all()
                    self.reply(201, {'job': job})
                else:
                    with changed:
                        store.finish(payload['id'], payload['state'], payload['report'])
                        changed.notify_all()
                    self.reply(200, {'ok': True})
            except (ValueError, KeyError, OSError, RecursionError):
                self.reply(400, {'error': 'Pedido inválido ou já existe uma ordem pendente.'})

    server = ThreadingHTTPServer(address, Handler)
    if tls is not None:
        try:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        except Exception:
            server.server_close()
            raise
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8769)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--certificate', type=Path)
    parser.add_argument('--private-key', type=Path)
    parser.add_argument('--render-proxy', action='store_true')
    args = parser.parse_args()
    if bool(args.certificate) != bool(args.private_key):
        parser.error('Informe o certificado e a chave privada juntos.')
    tls = None
    if args.certificate:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.certificate, args.private_key)
    agents = None
    chat_token = os.environ.get('NEO_ANDROID_CHAT_TOKEN', '')
    if os.getenv('NEO_AGENTS_ENABLED') == '1' and os.getenv('OPENAI_API_KEY') and chat_token:
        from neo_agent_panel import AgentAPI, AgentPanel
        namespace = hashlib.sha256(('neo-agents:' + chat_token).encode()).hexdigest()
        agents = AgentPanel(args.database, AgentAPI(os.environ['OPENAI_API_KEY']), namespace=namespace)
    with make_server((args.host, args.port), AndroidMailbox(args.database),
                     os.environ.get('NEO_ANDROID_DEVICE_TOKEN', ''),
                     chat_token, tls=tls,
                     render_proxy=args.render_proxy, agents=agents) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
