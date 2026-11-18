"""Independent OpenAI agent sessions for the authenticated Android panel."""
import http.client
import json
import re
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from urllib.parse import urlencode


ID = re.compile(r'[0-9a-f]{32}')
SESSION_ID = re.compile(r'[A-Za-z0-9_-]{1,200}')
ACTIVE = 'respondendo'


class AgentAPI:
    def __init__(self, key, model='gpt-6-astra'):
        self.key = key
        self.model = model

    @contextmanager
    def request(self, method, path, body=None, *, stream=False, submission=None):
        headers = {
            'Authorization': 'Bearer ' + self.key,
            'OpenAI-Beta': 'agents=v1',
            'Accept': 'text/event-stream' if stream else 'application/json',
        }
        if body is not None:
            headers['Content-Type'] = 'application/json'
        if submission:
            headers['Idempotency-Key'] = submission
        with closing(http.client.HTTPSConnection('api.openai.com', timeout=120)) as connection:
            connection.request(method, '/v1/agents/sessions' + path,
                               None if body is None else json.dumps(body), headers)
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError(self.error_message(response))
                if stream and not response.getheader('Content-Type', '').startswith('text/event-stream'):
                    raise RuntimeError('A API não abriu o fluxo de eventos da conversa.')
                yield response

    @staticmethod
    def error_message(response):
        try:
            code = json.loads(response.read(16384))['error']['code']
        except (ValueError, KeyError, TypeError):
            code = None
        if code in {'billing_not_active', 'credit_balance_exhausted', 'insufficient_quota'}:
            return 'O projeto da API não tem faturamento ou créditos disponíveis.'
        return f'A API da OpenAI recusou o pedido (HTTP {response.status}).'

    @staticmethod
    def events(response):
        data = []
        for raw in response:
            line = raw.decode('utf-8').rstrip('\r\n')
            if line.startswith('data:'):
                data.append(line.removeprefix('data:').lstrip())
            elif not line and data:
                frame = '\n'.join(data)
                data.clear()
                if frame == '[DONE]':
                    return
                yield json.loads(frame)

    def saved_sessions(self, namespace):
        query = urlencode({'metadata[neo_bridge]': namespace, 'limit': 100, 'order': 'asc'})
        with self.request('GET', '?' + query) as response:
            return json.load(response)['data']

    def saved_messages(self, session_id):
        if not SESSION_ID.fullmatch(session_id):
            raise ValueError('Identificador de sessão inválido.')
        with self.request('GET', '/' + session_id + '/items?order=desc&limit=100') as response:
            items = json.load(response)['data']
        messages = []
        for item in reversed(items):
            if item['type'] != 'message' or item.get('role') not in ('user', 'assistant'):
                continue
            fragments = [part['text'] for part in item['content']
                         if part['type'] in ('input_text', 'output_text')]
            if fragments:
                messages.append({'role': 'você' if item['role'] == 'user' else 'neo',
                                 'text': '\n\n'.join(fragments)[:4500]})
        return messages[-8:]

    def saved_status(self, session_id):
        with self.request('GET', '/' + session_id) as response:
            return json.load(response)['status']

    def run(self, session_id, text, submission, *, metadata=None):
        if not session_id:
            config = {
                'agent': {
                    'model': self.model,
                    'instructions': 'Responda em português. Informe o resultado e os bloqueios reais. '
                                    'Só execute ações dentro do escopo explícito do usuário.',
                },
                'environment': {'type': 'openai_hosted'},
                'input': text,
                'stream': True,
            }
            if metadata:
                config['metadata'] = metadata
            with self.request('POST', '', config, stream=True) as response:
                yield from self.events(response)
            return
        if not SESSION_ID.fullmatch(session_id):
            raise ValueError('Identificador de sessão inválido.')
        path = '/' + session_id + '/events'
        message = {'events': [{
            'type': 'agent.session.input.message',
            'input': [{'role': 'user', 'content': [{'type': 'input_text', 'text': text}]}],
        }]}
        with self.request('GET', path + '?stream=true', stream=True) as response:
            with self.request('POST', path, message, submission=submission):
                pass
            yield from self.events(response)


class AgentPanel:
    def __init__(self, database, provider, *, namespace=None):
        self.database = database
        self.provider = provider
        self.namespace = namespace
        self.restore_lock = threading.Lock()
        self.restored = namespace is None
        self.changed = threading.Condition()
        self.waiters = threading.BoundedSemaphore(4)
        self.runners = ThreadPoolExecutor(max_workers=4, thread_name_prefix='neo-agent')
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS neo_agent_chats (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            for row_id, data in db.execute('SELECT id, payload FROM neo_agent_chats').fetchall():
                chat = json.loads(data)
                if chat['state'] == ACTIVE:
                    chat['state'] = 'interrompida'
                    chat['notice'] = 'A ponte reiniciou durante o turno. Confira o estado antes de reenviar.'
                    chat['reload'] = bool(chat['session'])
                    self.save(db, row_id, chat)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            yield db

    @staticmethod
    def save(db, row_id, chat):
        db.execute('INSERT OR REPLACE INTO neo_agent_chats VALUES (?, ?)',
                   (row_id, json.dumps(chat, ensure_ascii=False)))

    @staticmethod
    def read(db, row_id):
        row = db.execute('SELECT payload FROM neo_agent_chats WHERE id=?', (row_id,)).fetchone()
        if row is None:
            raise KeyError('Essa conversa não foi encontrada na ponte.')
        return json.loads(row[0])

    @staticmethod
    def validate_id(chat_id):
        if not isinstance(chat_id, str) or not ID.fullmatch(chat_id):
            raise ValueError('Identificador inválido.')

    def snapshot(self):
        with self.connect() as db:
            chats = [json.loads(row[0]) for row in db.execute(
                'SELECT payload FROM neo_agent_chats ORDER BY rowid'
            ).fetchall()]
        chats.sort(key=lambda chat: chat['number'])
        return [{'id': chat['id'], 'title': chat['title'], 'state': chat['state'],
                 'preview': chat['messages'][-1]['text'][-210:] if chat['messages'] else ''}
                for chat in chats]

    def restore(self, selected):
        with self.restore_lock:
            if not self.restored:
                sessions = self.provider.saved_sessions(self.namespace)
                with self.changed:
                    with self.connect() as db:
                        for number, session in enumerate(sessions, start=1):
                            metadata = session.get('metadata', {})
                            row_id, session_id = metadata.get('neo_chat', ''), session['id']
                            if (metadata.get('neo_bridge') != self.namespace
                                    or not ID.fullmatch(row_id) or not SESSION_ID.fullmatch(session_id)):
                                continue
                            if db.execute('SELECT 1 FROM neo_agent_chats WHERE id=?', (row_id,)).fetchone():
                                continue
                            self.save(db, row_id, {
                                'id': row_id, 'number': number, 'title': f'Conversa {number}',
                                'state': 'recuperada', 'session': session_id, 'notice': '', 'messages': [],
                                'submissions': [], 'reload': True,
                            })
                    self.restored = True
                    self.changed.notify_all()
            chats = self.snapshot()
            selected = selected if any(chat['id'] == selected for chat in chats) else (
                chats[0]['id'] if chats else None
            )
            if selected:
                self.restore_history(selected)

    def restore_history(self, row_id):
        with self.connect() as db:
            chat = self.read(db, row_id)
        if not chat.get('reload') or chat['state'] == ACTIVE:
            return
        status = self.provider.saved_status(chat['session'])
        messages = self.provider.saved_messages(chat['session'])
        chat['messages'] = messages
        if messages and messages[0]['role'] == 'você':
            chat['title'] = ' '.join(messages[0]['text'].split())[:40]
        chat['reload'] = status == 'in_progress'
        chat['state'], chat['notice'] = {
            'idle': ('recuperada', ''),
            'in_progress': ('interrompida', 'A API ainda está processando o turno anterior.'),
            'requires_action': ('interrompida', 'A API aguarda uma ação para continuar.'),
            'failed': ('interrompida', 'A API registrou uma falha no turno anterior.'),
        }.get(status, ('interrompida', 'Não foi possível verificar o estado do turno anterior.'))
        self.persist(row_id, chat)

    def details(self, row_id):
        self.validate_id(row_id)
        with self.connect() as db:
            chat = self.read(db, row_id)
        return {key: chat[key] for key in ('id', 'title', 'state', 'notice', 'messages')}

    def create(self, row_id):
        self.validate_id(row_id)
        if not self.restored:
            self.restore('')
        with self.changed:
            with self.connect() as db:
                if db.execute('SELECT 1 FROM neo_agent_chats WHERE id=?', (row_id,)).fetchone():
                    return
                number = db.execute('SELECT COUNT(*) FROM neo_agent_chats').fetchone()[0] + 1
                if number > 30:
                    raise ValueError('Limite de 30 conversas nesta ponte.')
                self.save(db, row_id, {'id': row_id, 'number': number, 'title': f'Conversa {number}',
                                       'state': 'pronta', 'session': None, 'notice': '', 'messages': [],
                                       'submissions': []})
            self.changed.notify_all()

    def submit(self, row_id, text, submission):
        self.validate_id(row_id)
        self.validate_id(submission)
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 2000:
            raise ValueError('Informe uma mensagem de até 2.000 caracteres.')
        self.restore(row_id)
        with self.changed:
            with self.connect() as db:
                chat = self.read(db, row_id)
                if submission in chat['submissions']:
                    return
                if chat['state'] == ACTIVE or chat.get('reload'):
                    raise ValueError('A conversa já está respondendo.')
                if len(chat['submissions']) >= 100:
                    raise ValueError('Limite de mensagens desta conversa. Abra outra para continuar.')
                chat['submissions'].append(submission)
                chat['messages'] = chat['messages'][-6:] + [
                    {'role': 'você', 'text': text.strip()},
                    {'role': 'neo', 'text': ''},
                ]
                chat['state'], chat['notice'] = ACTIVE, ''
                if len(chat['submissions']) == 1 and not chat['session']:
                    chat['title'] = ' '.join(text.split())[:40]
                self.save(db, row_id, chat)
            self.changed.notify_all()
            self.runners.submit(self.run, row_id, chat, text.strip(), submission)

    def persist(self, row_id, chat):
        with self.changed:
            with self.connect() as db:
                self.save(db, row_id, chat)
            self.changed.notify_all()

    def run(self, row_id, chat, text, submission):
        parts = {}
        turn = None
        try:
            options = ({'metadata': {'neo_bridge': self.namespace, 'neo_chat': row_id}}
                       if self.namespace else {})
            with closing(self.provider.run(chat['session'], text, submission, **options)) as events:
                for event in events:
                    session = event.get('session_id') or (event.get('session') or {}).get('id')
                    if session and session != chat['session']:
                        if chat['session'] or not SESSION_ID.fullmatch(session):
                            continue
                        chat['session'] = session
                        self.persist(row_id, chat)
                    event_type = event['type']
                    event_turn = event.get('turn') or {}
                    if event_turn.get('subagent_id'):
                        continue
                    if event_type == 'agent.session.turn.started':
                        turn = event_turn.get('id') or event.get('turn_id')
                    if turn and (event.get('turn_id') or event_turn.get('id')) not in (None, turn):
                        continue
                    if event_type in {'agent.session.turn.output_text.delta', 'agent.session.turn.output_text.done'}:
                        part = (event.get('output_index', 0), event.get('content_index', 0))
                        value = (event['text'] if event_type.endswith('.done')
                                 else parts.get(part, '') + event['delta'])
                        parts[part] = value[:4500]
                        chat['messages'][-1]['text'] = '\n\n'.join(parts[key] for key in sorted(parts))[:4500]
                        self.persist(row_id, chat)
                    elif event_type == 'agent.session.turn.completed':
                        chat['state'] = 'concluída'
                        if not chat['messages'][-1]['text']:
                            chat['notice'] = 'O turno terminou sem texto disponível no painel.'
                        break
                    elif event_type in {'agent.session.turn.failed', 'agent.session.turn.cancelled',
                                        'agent.session.failed', 'agent.session.environment.failed',
                                        'agent.session.requires_action', 'error'}:
                        chat['state'] = 'interrompida'
                        chat['notice'] = ('O agente precisa de uma ação antes de continuar.'
                                          if event_type.endswith('.requires_action')
                                          else 'A API interrompeu ou cancelou a execução.')
                        break
        except RuntimeError as error:
            chat['state'], chat['notice'] = 'interrompida', str(error)
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            chat['state'], chat['notice'] = 'interrompida', 'A conexão com a API foi interrompida.'
        if chat['state'] == ACTIVE:
            chat['state'], chat['notice'] = 'interrompida', 'A conexão encerrou sem confirmar o resultado.'
        self.persist(row_id, chat)
