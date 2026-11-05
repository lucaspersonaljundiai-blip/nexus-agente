"""LINK hourly local health signal, not an autonomous ChatGPT-agent action.

The Windows scheduled task checks the broker using an authenticated WebSocket
and queues a short status message for the authorized Analista coordinator.
Only non-sensitive operational counts are included; no message contents.
"""
import asyncio
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from contextlib import closing

from websockets.asyncio.client import connect
from link_local.server import MAX_FRAME_BYTES
from link_local.server import DB, HOST, PORT, load_tokens


def hour_id(now):
    # Stable across retries in the same UTC hour; avoids duplicate notices.
    return 'link-health-' + datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%dT%H')


def backlog_count():
    with closing(sqlite3.connect(DB, timeout=5)) as db:
        return db.execute('''SELECT COUNT(*) FROM messages m LEFT JOIN
            acknowledgements a ON m.id=a.message_id
            LEFT JOIN rejections r ON m.id=r.message_id
            WHERE a.message_id IS NULL AND r.message_id IS NULL''').fetchone()[0]


async def verify_and_notify(now=None):
    keys = load_tokens()
    agent = 'LINKHealth' if 'LINKHealth' in keys else 'LINK'
    token = keys.get(agent)
    if not token or 'Analista' not in keys:
        raise RuntimeError('LINK health and Analista identities must be configured')
    timestamp = time.time() if now is None else float(now)
    mid = hour_id(timestamp)
    async with connect(f'ws://{HOST}:{PORT}', max_size=MAX_FRAME_BYTES) as ws:
        await ws.send(json.dumps({'agent': agent, 'token': token}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
        if ready != {'type': 'ready', 'agent': agent}:
            raise RuntimeError('LINK heartbeat authentication failed')
        await ws.send(json.dumps({'type': 'ping'}))
        while True:
            received = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            if received.get('type') == 'pong':
                break
            if received.get('type') == 'error':
                raise RuntimeError('LINK broker rejected heartbeat')
        waiting = backlog_count()
        # The durable message is queued even when Analista is offline.
        body = f'LINK local broker reachable; hour: {mid}. This is not proof of agent execution.'
        await ws.send(json.dumps({'type': 'send', 'id': mid,
                                  'to': 'Analista', 'kind': 'notice', 'body': body}))
        while True:
            received = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            if received.get('type') == 'stored' and received.get('id') == mid:
                return {'status': 'broker_reachable', 'notice_id': mid,
                        'duplicate': bool(received.get('duplicate')),
                        'pending_ack_count': waiting}
            if received.get('type') == 'error':
                raise RuntimeError('LINK broker rejected health notice')


def main():
    try:
        result = asyncio.run(verify_and_notify())
        with closing(sqlite3.connect(DB, timeout=5)) as db:
            db.execute('INSERT INTO heartbeats(checked_at,agent,state) VALUES (?,?,?)',
                       (int(time.time()), 'LINKHealth', 'broker_reachable'))
            db.commit()
        print(json.dumps(result))
    except Exception as exc:
        # Do not expose secrets, database paths, message bodies or exception strings.
        print(json.dumps({'status': 'broker_unreachable',
                          'error_class': type(exc).__name__}), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
