"""LINK CLI client for local pilot. Never prints or stores the shared token."""
import argparse
import asyncio
import json
import os
import sys
import uuid
from websockets.asyncio.client import connect

async def run(args):
    token = os.environ.get("LINK_AGENT_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("LINK_AGENT_TOKEN missing or too short")
    async with connect(f"ws://127.0.0.1:{args.port}", max_size=8192) as ws:
        await ws.send(json.dumps({"agent":args.agent,"token":token}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if ready.get("type") != "ready" or ready.get("agent") != args.agent:
            raise SystemExit("LINK authentication handshake failed")
        if args.command == "send":
            mid = str(uuid.uuid4())
            await ws.send(json.dumps({"type":"send","id":mid,"to":args.to,"body":args.body}))
            reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            if reply.get("type") != "stored" or reply.get("id") != mid:
                raise SystemExit("Message not confirmed stored")
            print(f"Stored {mid} for {args.to} (not yet confirmed delivered)")
        else:
            print(f"Listening as {args.agent}; Ctrl+C to stop")
            async for raw in ws:
                event = json.loads(raw)
                if event.get("type") == "message":
                    print(f"[{event['sender']}] {event['body']}", flush=True)
                    await ws.send(json.dumps({"type":"ack","id":event["id"]}))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--agent",required=True)
    p.add_argument("--port",type=int,default=8765)
    sub = p.add_subparsers(dest="command",required=True)
    s = sub.add_parser("send")
    s.add_argument("--to",required=True)
    s.add_argument("--body",required=True)
    sub.add_parser("listen")
    args = p.parse_args()
    try:
        asyncio.run(run(args))
    except (ConnectionError, OSError, asyncio.TimeoutError) as exc:
        print(f"LINK unavailable: {type(exc).__name__}",file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()
