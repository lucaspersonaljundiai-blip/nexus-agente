"""LINK pilot message broker. Loopback-only; does not control ChatGPT sessions.

Durability: SQLite transaction on every accepted send/ack. Delivery is at-least-once:
clients must deduplicate message IDs and ACK only after processing.
"""
import asyncio
import json
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

DATA_DIR = Path(os.environ.get('LINK_DATA_DIR', str(Path(os.environ['LOCALAPPDATA']) / 'NEXUS' / 'Link') if os.name == 'nt' and 'LOCALAPPDATA' in os.environ else str(Path.home() / '.nexus' / 'link')))
DB = Path(os.environ.get('LINK_DB', str(DATA_DIR / 'messages.sqlite3')))
HOST = '127.0.0.1'  # Never public-facing. Remote access needs a separately approved private tunnel.
PORT = int(os.environ.get('LINK_PORT', '8765'))
COORDINATOR = 'Analista'
TOKEN_FILE = Path(os.environ.get('LINK_KEYS_FILE', str(DATA_DIR / 'agent_keys.json')))
AGENT_TOKENS = None  # Loaded on startup from a private local file.
PEERS = {}
DELIVERIES = {}
MAX_FRAME_BYTES = 65536  # 4096 non-BMP characters can occupy 49152 JSON bytes.
MAX_INFLIGHT = 32  # Bound per-recipient memory; ACK/reject releases the next slot.
_NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
_ID = re.compile(r'^[A-Za-z0-9_-]{1,100}$')
KINDS = {'task', 'reply', 'notice'}


def load_tokens():
    """Read tokens without printing or logging their values."""
    try:
        tokens = json.loads(TOKEN_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise SystemExit('LINK private agent key file missing or invalid') from exc
    if not isinstance(tokens, dict) or COORDINATOR not in tokens:
        raise SystemExit('LINK needs a configured Analista identity')
    if any(not isinstance(name, str) or not _NAME.fullmatch(name)
           or not isinstance(token, str) or len(token) < 32
           for name, token in tokens.items()):
        raise SystemExit('LINK invalid agent configuration')
    if len(tokens.values()) != len(set(tokens.values())):
        raise SystemExit('LINK agents must have unique tokens')
    return tokens


@contextmanager
def database():
    db = sqlite3.connect(DB, timeout=5)
    try:
        db.execute('PRAGMA foreign_keys = ON')
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.execute('PRAGMA journal_mode = WAL')
        db.execute('''CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
            kind TEXT NOT NULL, correlation_id TEXT, body TEXT NOT NULL,
            created_at INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS acknowledgements (
            message_id TEXT PRIMARY KEY REFERENCES messages(id),
            recipient TEXT NOT NULL, acknowledged_at INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS rejections (
            message_id TEXT PRIMARY KEY REFERENCES messages(id), recipient TEXT NOT NULL,
            reason TEXT NOT NULL, rejected_at INTEGER NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS messages_recipient_created ON messages(recipient,created_at)')
        db.execute('''CREATE TABLE IF NOT EXISTS heartbeats (
            id INTEGER PRIMARY KEY, checked_at INTEGER NOT NULL, agent TEXT NOT NULL,
            state TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS presence (
            agent TEXT PRIMARY KEY, state TEXT NOT NULL, updated_at INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL,
            agent TEXT NOT NULL, message_id TEXT, created_at INTEGER NOT NULL)''')
        # Prevent stale ONLINE flags after an unclean restart.
        db.execute("UPDATE presence SET state='offline',updated_at=?", (time.time_ns(),))


def set_presence(agent, state):
    with database() as db:
        ts = time.time_ns()
        db.execute('''INSERT INTO presence(agent,state,updated_at) VALUES (?,?,?)
            ON CONFLICT(agent) DO UPDATE SET state=excluded.state,updated_at=excluded.updated_at''',
                   (agent,state,ts))
        db.execute('INSERT INTO audit_events(event,agent,message_id,created_at) VALUES (?,?,?,?)',
                   ('presence_' + state, agent, None, ts))


def presence_report():
    with database() as db:
        return [{'agent':a,'state':s,'updated_at':ts} for a,s,ts in
                db.execute('SELECT agent,state,updated_at FROM presence ORDER BY agent').fetchall()]


def pending_for(agent, exclude=(), limit=MAX_INFLIGHT):
    # Values stay parameterized, including identifiers held in the bounded window.
    excluded = tuple(exclude)
    clause = (' AND m.id NOT IN (' + ','.join('?' for _ in excluded) + ')') if excluded else ''
    with database() as db:
        return db.execute('''SELECT m.id,m.sender,m.kind,m.correlation_id,m.body,m.created_at
            FROM messages m LEFT JOIN acknowledgements a ON a.message_id=m.id
            LEFT JOIN rejections r ON r.message_id=m.id
            WHERE m.recipient=? AND a.message_id IS NULL AND r.message_id IS NULL'''
            + clause + ' ORDER BY m.created_at,m.rowid LIMIT ?', (agent, *excluded, limit)).fetchall()


class DeliveryWindow:
    """One bounded replay pump per connection; never block a sender on its peer."""
    def __init__(self, agent, ws):
        self.agent, self.ws = agent, ws
        self.inflight = set()
        self.wake = asyncio.Event()
        self.wake.set()
        self.task = None

    def complete(self, mid):
        self.inflight.discard(mid)
        self.wake.set()

    async def run(self):
        try:
            while True:
                await self.wake.wait()
                self.wake.clear()
                capacity = MAX_INFLIGHT - len(self.inflight)
                if capacity <= 0:
                    continue
                for row in pending_for(self.agent, self.inflight, capacity):
                    # Reserve before awaiting: a fast peer may ACK immediately.
                    self.inflight.add(row[0])
                    await asyncio.wait_for(self.ws.send(json.dumps(packet(row))), timeout=5)
        except ConnectionClosed:
            pass
        except (OSError, sqlite3.Error, asyncio.TimeoutError):
            # Unconfirmed rows remain durable and replay on reconnection.
            await self.ws.close(code=1011, reason='delivery unavailable')


def packet(row):
    mid, sender, kind, corr, body, created = row
    return {'type': 'message', 'id': mid, 'sender': sender, 'kind': kind,
            'correlation_id': corr, 'body': body, 'created_at': created}


def store(sender, evt):
    msgid, dest, body = evt.get('id'), evt.get('to'), evt.get('body')
    kind, corr = evt.get('kind', 'notice'), evt.get('correlation_id')
    if (not isinstance(msgid, str) or not _ID.fullmatch(msgid)
            or not isinstance(dest, str) or not _NAME.fullmatch(dest)
            or dest not in AGENT_TOKENS or dest == sender
            or (sender != COORDINATOR and dest != COORDINATOR)
            or not isinstance(body, str) or not 1 <= len(body) <= 4096
            or not isinstance(kind, str) or kind not in KINDS
            or (corr is not None and (not isinstance(corr, str) or not _ID.fullmatch(corr)))):
        return 'invalid_message', None, False
    created = time.time_ns()
    with database() as db:
        cursor = db.execute('''INSERT OR IGNORE INTO messages
            (id,sender,recipient,kind,correlation_id,body,created_at)
            VALUES (?,?,?,?,?,?,?)''', (msgid, sender, dest, kind, corr, body, created))
        new = cursor.rowcount == 1
        if new:
            db.execute('INSERT INTO audit_events(event,agent,message_id,created_at) VALUES (?,?,?,?)',
                       ('message_stored', sender, msgid, created))
        row = db.execute('''SELECT id,sender,recipient,kind,correlation_id,body,created_at
            FROM messages WHERE id=?''', (msgid,)).fetchone()
    if row[1:6] != (sender, dest, kind, corr, body):
        return 'id_conflict', None, False
    return None, packet((row[0], row[1], row[3], row[4], row[5], row[6])), new


def save_ack(agent, mid):
    if not isinstance(mid, str) or not _ID.fullmatch(mid):
        return False, None
    with database() as db:
        row = db.execute('SELECT sender FROM messages WHERE id=? AND recipient=?', (mid, agent)).fetchone()
        if not row or db.execute('SELECT 1 FROM rejections WHERE message_id=?', (mid,)).fetchone():
            return False, None
        ts = time.time_ns()
        cursor = db.execute('''INSERT OR IGNORE INTO acknowledgements
            (message_id,recipient,acknowledged_at) VALUES (?,?,?)''',
                   (mid, agent, ts))
        if cursor.rowcount:
            db.execute('INSERT INTO audit_events(event,agent,message_id,created_at) VALUES (?,?,?,?)',
                       ('message_acknowledged', agent, mid, ts))
    return True, row[0]


def save_rejection(agent, mid, reason):
    """Terminal transport rejection is NOT a task-processing ACK."""
    if (not isinstance(mid, str) or not _ID.fullmatch(mid)
            or reason != 'unmatched_reply'):
        return False, None
    with database() as db:
        row = db.execute('SELECT sender,kind FROM messages WHERE id=? AND recipient=?',
                         (mid, agent)).fetchone()
        if (not row or row[1] != 'reply'
                or db.execute('SELECT 1 FROM acknowledgements WHERE message_id=?', (mid,)).fetchone()):
            return False, None
        ts = time.time_ns()
        cursor = db.execute('''INSERT OR IGNORE INTO rejections
            (message_id,recipient,reason,rejected_at) VALUES (?,?,?,?)''',
            (mid, agent, reason, ts))
        if cursor.rowcount:
            db.execute('INSERT INTO audit_events(event,agent,message_id,created_at) VALUES (?,?,?,?)',
                       ('message_rejected', agent, mid, ts))
    return True, row[0]


def state_for(agent, mid):
    if not isinstance(mid, str) or not _ID.fullmatch(mid):
        return 'unknown'
    with database() as db:
        row = db.execute('''SELECT m.sender,m.recipient,a.message_id,r.message_id
            FROM messages m LEFT JOIN acknowledgements a ON a.message_id=m.id
            LEFT JOIN rejections r ON r.message_id=m.id WHERE m.id=?''', (mid,)).fetchone()
    if not row or agent not in row[:2]:
        return 'unknown'
    if row[3]:
        return 'rejected'
    return 'acknowledged' if row[2] else 'stored'


async def handler(ws):
    agent = None
    delivery = None
    try:
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if not isinstance(first, dict):
            await ws.close(code=1008, reason='invalid handshake')
            return
        agent, supplied = first.get('agent'), first.get('token')
        expected = AGENT_TOKENS.get(agent) if isinstance(agent, str) else None
        if (not isinstance(expected, str) or not isinstance(supplied, str)
                or not secrets.compare_digest(expected, supplied)):
            await ws.close(code=1008, reason='unauthorized')
            return
        if agent in PEERS:
            await ws.close(code=1008, reason='agent already connected')
            return
        PEERS[agent] = ws
        set_presence(agent, 'online')
        await ws.send(json.dumps({'type': 'ready', 'agent': agent}))
        delivery = DeliveryWindow(agent, ws)
        DELIVERIES[agent] = delivery
        delivery.task = asyncio.create_task(delivery.run())
        async for raw in ws:
            try:
                evt = json.loads(raw)
            except (TypeError, ValueError):
                await ws.send(json.dumps({'type': 'error', 'error': 'invalid_json'}))
                continue
            if not isinstance(evt, dict):
                await ws.send(json.dumps({'type': 'error', 'error': 'invalid_event'}))
                continue
            action = evt.get('type')
            if action == 'ping':
                set_presence(agent, 'online')
                await ws.send(json.dumps({'type': 'pong', 'time': int(time.time())}))
            elif action == 'agents' and agent in (COORDINATOR, 'LINK'):
                await ws.send(json.dumps({'type':'agents','states':presence_report()}))
            elif action == 'send':
                err, message, new = store(agent, evt)
                if err:
                    await ws.send(json.dumps({'type': 'error', 'error': err,
                                              'id': evt.get('id') if isinstance(evt.get('id'), str) else None}))
                    continue
                await ws.send(json.dumps({'type': 'stored', 'id': message['id'], 'duplicate': not new}))
                target = DELIVERIES.get(evt['to'])
                if target:
                    target.wake.set()
            elif action == 'ack':
                mid = evt.get('id')
                ok, sender = save_ack(agent, mid)
                await ws.send(json.dumps({'type': 'ack_saved' if ok else 'error',
                                          'id': mid if isinstance(mid, str) else None,
                                          **({} if ok else {'error': 'invalid_ack'})}))
                if ok:
                    delivery.complete(mid)
                if ok and sender in PEERS:
                    try:
                        await PEERS[sender].send(json.dumps({'type': 'delivered', 'id': mid, 'by': agent}))
                    except Exception:
                        pass
            elif action == 'reject':
                mid = evt.get('id')
                ok, sender = save_rejection(agent, mid, evt.get('reason'))
                await ws.send(json.dumps({'type': 'reject_saved' if ok else 'error',
                    'id': mid if isinstance(mid, str) else None,
                    **({} if ok else {'error': 'invalid_rejection'})}))
                if ok:
                    delivery.complete(mid)
                    peer = PEERS.get(sender)
                    if peer:
                        try:
                            await peer.send(json.dumps({'type': 'rejected', 'id': mid,
                                'by': agent, 'reason': 'unmatched_reply'}))
                        except ConnectionClosed:
                            pass
            elif action == 'status':
                await ws.send(json.dumps({'type': 'status', 'id': evt.get('id'),
                                          'state': state_for(agent, evt.get('id'))}))
            else:
                await ws.send(json.dumps({'type': 'error', 'error': 'unknown_action'}))
    except ConnectionClosed:
        pass
    except (asyncio.TimeoutError, TypeError, ValueError):
        await ws.close(code=1008, reason='invalid handshake')
    finally:
        if delivery is not None:
            delivery.task.cancel()
            await asyncio.gather(delivery.task, return_exceptions=True)
        if isinstance(agent, str) and PEERS.get(agent) is ws:
            DELIVERIES.pop(agent, None)
            PEERS.pop(agent, None)
            set_presence(agent, 'offline')


async def main():
    global AGENT_TOKENS
    AGENT_TOKENS = load_tokens()
    init_db()
    async with serve(handler, HOST, PORT, max_size=MAX_FRAME_BYTES, max_queue=16,
                     ping_interval=20, ping_timeout=20):
        print(f'LINK listening on loopback port {PORT}', flush=True)
        await asyncio.Future()


if __name__ == '__main__':
    asyncio.run(main())
