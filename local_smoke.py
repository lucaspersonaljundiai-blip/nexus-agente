"""Cross-process smoke test, isolated from owner Windows and production services."""
import json
import hashlib
import sqlite3
import os
import secrets
import queue
import threading
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import closing
from link_local.smoke_support import isolated_environment

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable


def read_line(proc, timeout=6):
    # select.select() cannot wait on subprocess pipes on Windows.
    output = queue.Queue(maxsize=1)
    def reader():
        output.put(proc.stdout.readline().strip())
    threading.Thread(target=reader, daemon=True).start()
    try:
        line = output.get(timeout=timeout)
    except queue.Empty:
        raise RuntimeError('Timed out reading subprocess') from None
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
        # ephemeral free port
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        env = isolated_environment(path, ROOT, port)
        def agent_env(agent):
            return dict(env,LINK_AGENT_TOKEN=tokens[agent])
        server = subprocess.Popen([PYTHON,'-m','link_local.server'],cwd=ROOT,env=env,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        receiver = None
        worker = None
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
            server.stdout.close(); server.stderr.close()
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
            # Separately running bounded executor fixture: processes SHA-256, replies and ACKs.
            # This deliberately does NOT masquerade as a real ChatGPT agent.
            worker=subprocess.Popen([PYTHON,'-m','link_local.worker_fixture','--agent','Engenheiro','--port',str(port)],
                                    cwd=ROOT,env=agent_env('Engenheiro'),stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE,text=True)
            for _ in range(30):
                with closing(sqlite3.connect(path/'messages.sqlite3')) as conn:
                    row=conn.execute('SELECT state FROM presence WHERE agent=?',('Engenheiro',)).fetchone()
                if row and row[0]=='online':
                    break
                time.sleep(.05)
            assert row and row[0]=='online','Worker fixture failed to connect'
            # Free Analista identity for one-shot CLI sender.
            receiver.terminate()
            receiver.wait(timeout=4)
            receiver.stdout.close(); receiver.stderr.close()
            receiver=None
            task=json.loads(run(['client','--agent','Analista','--port',str(port),'send',
                    '--to','Engenheiro','--kind','task','--body','test computation'],agent_env('Analista')))
            assert task['type']=='stored',task
            expected_hash=hashlib.sha256(b'test computation').hexdigest()
            for _ in range(30):
                with closing(sqlite3.connect(path/'messages.sqlite3')) as conn:
                    row=conn.execute('SELECT body,correlation_id FROM messages WHERE sender=? AND recipient=? AND kind=?',
                                     ('Engenheiro','Analista','reply')).fetchone()
                if row:break
                time.sleep(.05)
            assert row==(expected_hash,task['id']), row
            with closing(sqlite3.connect(path/'messages.sqlite3')) as conn:
                ack=conn.execute('SELECT 1 FROM acknowledgements WHERE message_id=?',(task['id'],)).fetchone()
            assert ack is not None,'Executor ACK missing'
            heartbeat=run(['heartbeat'],env)
            assert json.loads(heartbeat)['status']=='broker_reachable',heartbeat
            print('PASS: independent processes, reboot replay, persistent ACK, bounded executor callback/reply, heartbeat')
        finally:
            if worker:
                worker.terminate()
                worker.wait(timeout=4)
            if receiver:
                receiver.terminate()
                receiver.wait(timeout=4)
            server.terminate()
            server.wait(timeout=4)
            for proc in (worker, receiver, server):
                if proc:
                    for stream in (proc.stdout, proc.stderr):
                        if stream: stream.close()


if __name__=='__main__':
    main()
