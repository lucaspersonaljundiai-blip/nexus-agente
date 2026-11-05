"""LINK local client. A CLI is NOT an autonomous ChatGPT agent."""
import argparse
import asyncio
import json
import os
import sys
import uuid

from websockets.asyncio.client import connect
from link_local.server import MAX_FRAME_BYTES
from websockets.exceptions import ConnectionClosed


async def event(ws, timeout=5):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def wait_for_control(ws, expected_type, expected_id=None, *, timeout=5):
    """Skip replayed work without ACK; bound the whole control exchange.

    Pending application messages remain in SQLite for the actual consumer.
    A control command must never print those bodies instead of its own reply.
    """
    async with asyncio.timeout(timeout):
        while True:
            response = json.loads(await ws.recv())
            if not isinstance(response, dict):
                raise ValueError('Invalid broker response')
            matches_id = expected_id is None or response.get('id') == expected_id
            if response.get('type') == 'error' and matches_id:
                print(json.dumps(response), flush=True)
                raise SystemExit(2)
            if response.get('type') == expected_type and matches_id:
                return response


async def cli(args):
    token = os.environ.get('LINK_AGENT_TOKEN')
    if not token or len(token) < 32:
        raise SystemExit('LINK_AGENT_TOKEN must be set to this specific executor key')
    async with connect(f'ws://127.0.0.1:{args.port}', max_size=MAX_FRAME_BYTES,
                       open_timeout=5, close_timeout=1) as ws:
        await ws.send(json.dumps({'agent': args.agent, 'token': token}))
        reply = await event(ws)
        if reply != {'type':'ready', 'agent':args.agent}:
            raise SystemExit('Unable to authenticate this agent')
        if args.command == 'ping':
            await ws.send(json.dumps({'type': 'ping'}))
            print(json.dumps(await wait_for_control(ws, 'pong')), flush=True)
        elif args.command == 'send':
            mid = str(uuid.uuid4())
            await ws.send(json.dumps({'type': 'send', 'id': mid, 'to':args.to,
                                      'body':args.body, 'kind':args.kind,
                                      'correlation_id':args.correlation_id}))
            print(json.dumps(await wait_for_control(ws, 'stored', mid)), flush=True)
        elif args.command == 'status':
            await ws.send(json.dumps({'type':'status', 'id':args.id}))
            print(json.dumps(await wait_for_control(ws, 'status', args.id)), flush=True)
        elif args.command == 'agents':
            await ws.send(json.dumps({'type':'agents'}))
            print(json.dumps(await wait_for_control(ws, 'agents')), flush=True)
        elif args.command == 'listen':
            print(f'Connected as {args.agent}. ACK after processing tasks via an authorized executor.', flush=True)
            async for raw in ws:
                received = json.loads(raw)
                if received.get('type') == 'message':
                    print(json.dumps(received, ensure_ascii=False), flush=True)
                    if args.ack_after_print:
                        # Transport receipt only, not proof that a real agent executed a task.
                        await ws.send(json.dumps({'type':'ack','id':received['id']}))


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--agent', required=True)
    ap.add_argument('--port', type=int, default=8765)
    sub=ap.add_subparsers(dest='command',required=True)
    send=sub.add_parser('send')
    send.add_argument('--to',required=True)
    send.add_argument('--body',required=True)
    send.add_argument('--kind',choices=['task','reply','notice'],default='notice')
    send.add_argument('--correlation-id')
    listen=sub.add_parser('listen')
    listen.add_argument('--ack-after-print',action='store_true')
    stat=sub.add_parser('status')
    stat.add_argument('--id',required=True)
    sub.add_parser('ping')
    sub.add_parser('agents')
    args=ap.parse_args()
    try:
        asyncio.run(cli(args))
    except (OSError,ConnectionClosed,asyncio.TimeoutError,ValueError) as e:
        print(f'LINK connection failed: {type(e).__name__}',file=sys.stderr)
        raise SystemExit(1)


if __name__=='__main__':
    main()
