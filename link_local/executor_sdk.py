"""Opt-in adapter for a REAL separately authorized executor process.

A handler here is an external trusted callback. This module does not create a
ChatGPT agent, use an LLM API, or execute commands contained in messages.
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
from link_local.server import DATA_DIR, COORDINATOR


def prepare(db):
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS processed (
                id TEXT PRIMARY KEY, result_json TEXT NOT NULL)''')


def checkpoint_get(db, mid):
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute('SELECT result_json FROM processed WHERE id=?', (mid,)).fetchone()
    return json.loads(row[0]) if row else None


def checkpoint_put(db, mid, result):
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            conn.execute('INSERT OR IGNORE INTO processed(id,result_json) VALUES (?,?)',
                         (mid, json.dumps(result)))


async def run_executor(agent, token, handler, *, port=8765, checkpoint=None):
    """Run a real callback-driven executor until disconnected.

    handler(message: dict) -> str | None | awaitable of those values.
    A string result is a reply to the coordinator. None means task processed,
    but without a reply. Only ACK after the external callback and any reply
    have been checkpointed/stored. Exceptions leave messages unacknowledged.
    """
    if not isinstance(token, str) or len(token) < 32 or not callable(handler):
        raise ValueError('Authorized agent token and callable handler required')
    db = Path(checkpoint) if checkpoint else DATA_DIR / (agent + '-processed.sqlite3')
    prepare(db)
    pending = deque()

    async with connect(f'ws://127.0.0.1:{port}', max_size=MAX_FRAME_BYTES) as ws:
        await ws.send(json.dumps({'agent': agent, 'token':token}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if ready.get('type') != 'ready' or ready.get('agent') != agent:
            raise PermissionError('Executor not authorized')

        async def wait_for_type(expected_type, expected_id):
            while True:
                event = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                if event.get('type') == expected_type and event.get('id') == expected_id:
                    return event
                if event.get('type') == 'message':
                    pending.append(event)
                elif event.get('type') == 'error':
                    raise RuntimeError('Broker rejected executor operation')

        while True:
            if pending:
                message = pending.popleft()
            else:
                message = json.loads(await ws.recv())
            if message.get('type') != 'message':
                continue
            mid = message['id']
            record = checkpoint_get(db, mid)
            if record is None:
                result = handler(message)
                if inspect.isawaitable(result):
                    result = await result
                if result is not None and (not isinstance(result, str) or not 1 <= len(result) <= 4096):
                    raise ValueError('Executor must return a bounded string or None')
                record = {'body': result}
                checkpoint_put(db, mid, record)
            if record['body'] is not None:
                destination = message['sender']
                # The broker enforces routing through Analista.
                if agent != COORDINATOR and destination != COORDINATOR:
                    raise PermissionError('Unexpected task outside Analista route')
                reply_id = 'reply-' + hashlib.sha256((agent + ':' + mid).encode()).hexdigest()[:40]
                await ws.send(json.dumps({'type':'send','id':reply_id,'to':destination,
                                          'body':record['body'], 'kind':'reply',
                                          'correlation_id':mid}))
                stored = await wait_for_type('stored', reply_id)
                if stored.get('type') != 'stored':
                    raise RuntimeError('Reply not stored')
            await ws.send(json.dumps({'type':'ack','id':mid}))
            await wait_for_type('ack_saved', mid)


async def run_forever(agent, token, handler, *, port=8765, checkpoint=None, stop=None):
    """Reconnect after transient transport failures without repeating checkpointed work.

    Authentication/configuration/handler failures are NOT silently retried.
    """
    from websockets.exceptions import ConnectionClosed

    delay = 1.0
    while stop is None or not stop.is_set():
        try:
            await run_executor(agent, token, handler, port=port, checkpoint=checkpoint)
        except asyncio.CancelledError:
            raise
        except (OSError, ConnectionClosed, asyncio.TimeoutError):
            pass
        delay = min(30.0, delay * 2.0)
        if stop is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(delay)
