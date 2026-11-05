"""Independent-process LINK routing evidence; fixtures are not ChatGPT chats."""
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import closing
from link_local.smoke_support import isolated_environment

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable


def start(module, env, *args):
    return subprocess.Popen([PYTHON, '-m', 'link_local.' + module, *args],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)


def cli(env, agent, port, *args):
    e = dict(env, LINK_AGENT_TOKEN=env['TEST_TOKENS'][agent])
    e.pop('TEST_TOKENS')
    p = subprocess.run([PYTHON, '-m', 'link_local.client', '--agent', agent, '--port', str(port), *args],
                       cwd=ROOT, env=e, capture_output=True, text=True, timeout=8)
    if p.returncode:
        raise RuntimeError(f'CLI {agent} failed with {p.returncode}: {p.stderr[:150]}')
    return json.loads(p.stdout)


def wait_until(predicate, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(.05)
    return False


def main():
    with tempfile.TemporaryDirectory(prefix='link-handoff-') as temp:
        path = Path(temp)
        tokens = {name: secrets.token_urlsafe(48) for name in
                  ('Analista', 'Skynet', 'Engenheiro', 'LINKHealth')}
        (path / 'agent_keys.json').write_text(json.dumps(tokens), encoding='utf-8')
        with socket.socket() as socket_probe:
            socket_probe.bind(('127.0.0.1', 0))
            port = socket_probe.getsockname()[1]
        env = isolated_environment(path, ROOT, port)
        env['TEST_TOKENS'] = tokens
        clean_env = {key:val for key,val in env.items() if key != 'TEST_TOKENS'}
        broker = start('server', clean_env)
        analyst = None
        engineer = None
        try:
            def is_up():
                try:
                    return cli(env, 'Skynet', port, 'ping')['type'] == 'pong'
                except (OSError, RuntimeError, subprocess.TimeoutExpired):
                    return False
            assert wait_until(is_up), 'Broker was not reachable'
            analyst = start('coordinator_fixture', dict(clean_env, LINK_AGENT_TOKEN=tokens['Analista']),
                            '--port', str(port))
            engineer = start('worker_fixture', dict(clean_env, LINK_AGENT_TOKEN=tokens['Engenheiro']),
                             '--agent', 'Engenheiro', '--port', str(port))
            def online():
                with closing(sqlite3.connect(path / 'messages.sqlite3')) as conn:
                    names = {row[0] for row in conn.execute(
                        "SELECT agent FROM presence WHERE state='online'")}
                return {'Analista', 'Engenheiro'} <= names
            assert wait_until(online), 'Independent executor fixture did not connect'
            task_body = 'somente teste de integração'
            sent = cli(env, 'Skynet', port, 'send', '--to', 'Analista',
                       '--kind', 'task', '--body', task_body)
            assert sent['type'] == 'stored'
            source_id = sent['id']
            expected = hashlib.sha256(task_body.encode()).hexdigest()
            def finished():
                with closing(sqlite3.connect(path / 'messages.sqlite3')) as conn:
                    result = conn.execute('''SELECT id,body,correlation_id FROM messages
                        WHERE sender='Analista' AND recipient='Skynet' AND kind='reply' ''').fetchone()
                    ack = conn.execute('SELECT COUNT(*) FROM acknowledgements').fetchone()[0]
                return result if result and result[1:] == (expected, source_id) and ack >= 3 else None
            assert wait_until(finished), 'Correlated task/reply/ACK chain not completed'
            reply_id,_,_ = finished()
            # Offline Skynet can fetch persisted reply after its CLI sender disconnected.
            # The status endpoint proves stored; receipt is checked below using SQLite.
            status = cli(env, 'Skynet', port, 'status', '--id', reply_id)
            assert status['state'] == 'stored', status
            with closing(sqlite3.connect(path / 'messages.sqlite3')) as conn:
                selfcheck = conn.execute('''SELECT COUNT(*) FROM messages WHERE id=?''', (reply_id,)).fetchone()[0]
                assert selfcheck == 1
            print('PASS: 4 independent processes broker+Analista-fixture+Engenheiro-fixture+Skynet-CLI, task delegation, SHA-256 execution, correlated durable return and ACK chain')
        finally:
            for proc in (engineer, analyst, broker):
                if proc:
                    proc.terminate()
                    try:proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:proc.kill(); proc.wait(timeout=4)
                    if proc.stderr: proc.stderr.close()


if __name__ == '__main__':
    main()
