"""Isolated LOCAL TEST fixture. This is NOT a real NEXUS/ChatGPT agent.

Executes only the fixed SHA-256 example, never arbitrary message commands.
"""
import argparse
import asyncio
import hashlib
import os

from link_local.executor_sdk import run_forever


async def handle(message):
    if message.get('kind') != 'task':
        return None
    return hashlib.sha256(message['body'].encode('utf-8')).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--agent', required=True)
    ap.add_argument('--port', type=int, default=8765)
    args = ap.parse_args()
    token = os.environ.get('LINK_AGENT_TOKEN', '')
    asyncio.run(run_forever(args.agent, token, handle, port=args.port))


if __name__ == '__main__':
    main()
