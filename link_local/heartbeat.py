"""Hourly LINK liveness check; verifies broker, not ChatGPT-agent execution."""
import asyncio
import json
import sqlite3
import sys
import time

from websockets.asyncio.client import connect
from link_local.server import AGENT_TOKENS, DB, HOST, PORT, TOKEN_FILE, load_tokens


async def verify():
    keys = load_tokens()
    agent = 'LINKHealth' if 'LINKHealth' in keys else 'LINK'
    token = keys.get(agent)
    if not token:
        raise RuntimeError('LINK heartbeat identity not configured')
    async with connect(f'ws://{HOST}:{PORT}', max_size=8192) as ws:
        await ws.send(json.dumps({'agent':agent, 'token':token}))
        ready = json.loads(await asyncio.wait_for(ws.recv(),timeout=3))
        if ready.get('type')!='ready':
            raise RuntimeError('LINK authentication failed')
        await ws.send(json.dumps({'type':'ping'}))
        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(),timeout=3))
            if message.get('type')=='pong':
                return


def main():
    try:
        asyncio.run(verify())
        with sqlite3.connect(DB,timeout=5) as db:
            db.execute('INSERT INTO heartbeats(checked_at,agent,state) VALUES (?,?,?)',
                       (int(time.time()),'LINK','broker_reachable'))
        print(json.dumps({'status':'broker_reachable', 'agent':'LINK'}))
    except (Exception, OSError) as exc:
        print(json.dumps({'status':'broker_unreachable','error_class':type(exc).__name__}),file=sys.stderr)
        raise SystemExit(1)


if __name__=='__main__':
    main()
