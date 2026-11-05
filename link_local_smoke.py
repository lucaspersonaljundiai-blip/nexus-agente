"""Cross-process smoke test, isolated from owner Windows and production services."""
import json
import os
import secrets
import select
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable


def read_line(proc, timeout=6):
    readable, _, _ = select.select([proc.stdout], [], [], timeout)
    if not readable:
        raise RuntimeError('Timed out reading subprocess')
    line = proc.stdout.readline().strip()
    if not line:
        raise RuntimeError('Subprocess closed unexpectedly')
    return line


def run(args, env):
    p = subprocess.run([PYTHON, '-m', 'link_local.' + args[0], *args[1:]],
                       cwd=ROOT, env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=8)
    if p.returncode:
        raise RuntimeError(f'{args[0]} failed with code {p.returncode}: {p.stderr}')
    return p.stdout.strip()


def main():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        tokens = {name: secrets.token_urlsafe(48) for name in ('Skynet','Analista','LINK','Engenheiro')}
        (path/'agent_keys.json').write_text(json.dumps(tokens),encoding='utf-8')
        env = dict(os.environ, LINK_DATA_DIR=str(path), PYTHONPATH=str(ROOT))
        # ephemeral free port
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        env['LINK_PORT'] = str(port)
        def agent_env(agent):
            return dict(env,LINK_AGENT_TOKEN=tokens[agent])
        server = subprocess.Popen([PYTHON,'-m','link_local.server'],cwd=ROOT,env=env,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        receiver = None
        try:
            line = read_line(server)
            assert 'LINK listening' in line, line
            # Skynet sends task while Analista offline.
            sent=json.loads(run(['client','--agent','Skynet','--port',str(port),'send',
                    '--to','Analista','--kind','task','--body','hello from independent process'],agent_env('Skynet')))
            assert sent['type']=='stored',sent
            mid = sent['id']
            before=json.loads(run(['client','--agent','Skynet','--port',str(port),'status','--id',mid],agent_env('Skynet')))
            assert before['state']=='stored',before
            # Entire broker process restart, same DB.
            server.terminate()
            server.wait(timeout=4)
            server=subprocess.Popen([PYTHON,'-m','link_local.server'],cwd=ROOT,env=env,
                                   stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            assert 'LINK listening' in read_line(server)
            receiver=subprocess.Popen([PYTHON,'-u','-m','link_local.client','--agent','Analista','--port',str(port),
                                      'listen','--ack-after-print'],cwd=ROOT,env=agent_env('Analista'),
                                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            assert 'Connected as Analista' in read_line(receiver)
            event=json.loads(read_line(receiver))
            assert event['id']==mid and event['body']=='hello from independent process',event
            # ACK persistence before checking status
            for attempt in range(10):
                after=json.loads(run(['client','--agent','Skynet','--port',str(port),'status','--id',mid],agent_env('Skynet')))
                if after['state']=='acknowledged':
                    break
                time.sleep(.1)
            assert after['state']=='acknowledged',after
            heartbeat=run(['heartbeat'],env)
            assert json.loads(heartbeat)['status']=='broker_reachable',heartbeat
            print('PASS: separate processes, offline replay across broker restart, persistent ACK, hourly heartbeat')
        finally:
            if receiver:
                receiver.terminate()
                receiver.wait(timeout=4)
            server.terminate()
            server.wait(timeout=4)


if __name__=='__main__':
    main()
