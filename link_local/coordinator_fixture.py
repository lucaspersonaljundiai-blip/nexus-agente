"""Test-only Analista routing fixture; NOT the real ChatGPT Analista.

It delegates a fixed harmless SHA-256 task to the Engenheiro test worker.
Never enable this fixture as an operational decision-making agent.
"""
import argparse
import asyncio
import os
from link_local.coordinator_sdk import run_forever_coordinator


def decide(message):
    if message.get('kind') != 'task':
        raise ValueError('Only test tasks may be delegated')
    return ('Engenheiro', message['body'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8765)
    args = ap.parse_args()
    asyncio.run(run_forever_coordinator(
        os.environ.get('LINK_AGENT_TOKEN', ''), decide, port=args.port))


if __name__ == '__main__':
    main()
