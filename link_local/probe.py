"""Bounded authenticated liveness probe; does not enqueue tasks or claim agents."""
import asyncio
import json
import sys
from websockets.asyncio.client import connect
from .server import HOST, PORT, MAX_FRAME_BYTES, load_tokens


async def probe():
    keys = load_tokens()
    agent = 'LINKHealth' if 'LINKHealth' in keys else 'LINK'
    token = keys.get(agent)
    if not token:
        raise ValueError('No health identity')
    async with asyncio.timeout(5):
        async with connect(f'ws://{HOST}:{PORT}', max_size=MAX_FRAME_BYTES,
                           open_timeout=3, close_timeout=1) as ws:
            await ws.send(json.dumps({'agent': agent, 'token': token}))
            ready = json.loads(await ws.recv())
            if ready != {'type': 'ready', 'agent': agent}:
                raise PermissionError('Authentication failed')
            await ws.send(json.dumps({'type': 'ping'}))
            while True:
                event = json.loads(await ws.recv())
                if event.get('type') == 'pong':
                    return {'status': 'broker_reachable', 'real_agents_verified': False}
                if event.get('type') == 'error':
                    raise RuntimeError('Ping rejected')
                # Do not ACK pending application messages: probing is not processing.


def main():
    try:
        result = asyncio.run(probe())
    except (Exception, SystemExit):
        print(json.dumps({'status': 'broker_unreachable', 'real_agents_verified': False}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
