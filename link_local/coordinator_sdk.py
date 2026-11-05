"""Authorized Analista coordination adapter for the local LINK transport.

This SDK does not implement or impersonate the actual ChatGPT Analista.
Supply a separate, approved decision callback from the real executor. The
callback may decide to respond directly, or delegate to a named agent. This
module never interprets incoming text as commands or loads arbitrary plugins.
"""
import asyncio
import hashlib
import inspect
import json
import sqlite3
from collections import deque
from contextlib import closing
from pathlib import Path

from websockets.asyncio.client import connect
from link_local.server import MAX_FRAME_BYTES
from websockets.exceptions import ConnectionClosed

from link_local.server import DATA_DIR, COORDINATOR


def route_id(tag, message_id):
    return tag + '-' + hashlib.sha256(message_id.encode('ascii')).hexdigest()[:40]


def init_checkpoint(db_path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db:
        with db:
            db.execute('''CREATE TABLE IF NOT EXISTS routes (
                incoming_id TEXT PRIMARY KEY, sender TEXT NOT NULL,
                destination TEXT, body TEXT NOT NULL, outgoing_id TEXT NOT NULL UNIQUE)''')


def checkpoint_get(db_path, incoming_id):
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute('''SELECT sender,destination,body,outgoing_id FROM routes
            WHERE incoming_id=?''', (incoming_id,)).fetchone()


def checkpoint_route(db_path, incoming_id, sender, destination, body, outgoing_id):
    with closing(sqlite3.connect(db_path)) as db:
        with db:
            db.execute('''INSERT OR IGNORE INTO routes
                (incoming_id,sender,destination,body,outgoing_id)
                VALUES (?,?,?,?,?)''', (incoming_id, sender, destination, body, outgoing_id))
    return checkpoint_get(db_path, incoming_id)


def route_from_reply(db_path, sender, forwarded_id):
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute('''SELECT incoming_id,sender FROM routes
            WHERE outgoing_id=? AND destination=?''', (forwarded_id, sender)).fetchone()


async def run_coordinator(token, decision, *, port=8765, checkpoint=None):
    """Bridge an authorized Analista decision callback into LINK.

    decision(task: dict) -> str OR (destination: str, delegated_body: str).
    Returns are checkpointed before transmission, so retries resend stable IDs.
    Messages must already pass authenticated LINK transport checks. No other
    executor is created by this SDK.
    """
    if not isinstance(token, str) or len(token) < 32 or not callable(decision):
        raise ValueError('Analista token and authorized decision callback required')
    db_path = Path(checkpoint) if checkpoint else DATA_DIR / 'analista-routes.sqlite3'
    init_checkpoint(db_path)
    pending = deque()

    async with connect(f'ws://127.0.0.1:{port}', max_size=MAX_FRAME_BYTES) as ws:
        await ws.send(json.dumps({'agent': COORDINATOR, 'token': token}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if ready != {'type': 'ready', 'agent': COORDINATOR}:
            raise PermissionError('Coordinator identity not authorized')

        async def wait_for(event_type, mid):
            while True:
                evt = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                if evt.get('type') == event_type and evt.get('id') == mid:
                    return evt
                if evt.get('type') == 'message':
                    pending.append(evt)
                elif evt.get('type') == 'error':
                    raise RuntimeError('Broker rejected Analista operation')

        async def store_and_confirm(message):
            await ws.send(json.dumps(message))
            await wait_for('stored', message['id'])

        async def ack(mid):
            await ws.send(json.dumps({'type': 'ack', 'id': mid}))
            await wait_for('ack_saved', mid)

        while True:
            msg = pending.popleft() if pending else json.loads(await ws.recv())
            if msg.get('type') != 'message':
                continue
            mid, sender = msg['id'], msg['sender']
            if msg['kind'] == 'task':
                row = checkpoint_get(db_path, mid)
                if row is None:
                    answer = decision(msg)
                    if inspect.isawaitable(answer):
                        answer = await answer
                    if isinstance(answer, str):
                        destination, body = None, answer
                        outgoing = route_id('analista-answer', mid)
                    elif (isinstance(answer, tuple) and len(answer) == 2
                          and isinstance(answer[0], str) and isinstance(answer[1], str)):
                        destination, body = answer
                        outgoing = route_id('analista-route', mid)
                    else:
                        raise ValueError('Analista decision must return text or (target,text)')
                    if not 1 <= len(body) <= 4096 or (destination is not None and destination in (COORDINATOR, sender)):
                        raise ValueError('Invalid delegated message or destination')
                    row = checkpoint_route(db_path, mid, sender, destination, body, outgoing)
                original_sender, destination, body, outgoing = row
                if original_sender != sender:
                    raise PermissionError('Task ID reused with different origin')
                await store_and_confirm({'type': 'send', 'id': outgoing,
                    'to': destination or sender,
                    'body': body, 'kind': 'task' if destination else 'reply',
                    'correlation_id': mid})
                await ack(mid)
            elif msg['kind'] == 'reply':
                route = route_from_reply(db_path, sender, msg.get('correlation_id'))
                if route is None:
                    # Reject durably without claiming successful task execution.
                    # One unsolicited reply must not kill the entire coordinator.
                    await ws.send(json.dumps({'type': 'reject', 'id': mid,
                                              'reason': 'unmatched_reply'}))
                    await wait_for('reject_saved', mid)
                    continue
                original_id, original_sender = route
                await store_and_confirm({'type': 'send',
                    'id': route_id('analista-return', mid), 'to': original_sender,
                    'body': msg['body'], 'kind': 'reply',
                    'correlation_id': original_id})
                await ack(mid)
            else:
                # A notice is information, not a delegated task. Mark received.
                await ack(mid)


async def run_forever_coordinator(token, decision, *, port=8765, checkpoint=None, stop=None):
    delay = 1.0
    while stop is None or not stop.is_set():
        try:
            await run_coordinator(token, decision, port=port, checkpoint=checkpoint)
        except asyncio.CancelledError:
            raise
        except (OSError, ConnectionClosed, asyncio.TimeoutError):
            pass
        delay = min(30.0, delay * 2.0)
        if stop is None:
            await asyncio.sleep(delay)
        else:
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except asyncio.TimeoutError:
                pass
