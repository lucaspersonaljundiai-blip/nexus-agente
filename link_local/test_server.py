"""Integration tests using actual localhost sockets and a real SQLite file."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from link_local import server
from link_local.executor_sdk import run_executor

TOKENS = {
    'Analista': 'analista-' + 'a' * 40,
    'Skynet': 'skynet-' + 'b' * 40,
    'Engenheiro': 'engenheiro-' + 'c' * 40,
    'LINK': 'link-' + 'd' * 40,
}


async def recv(ws, timeout=1):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))


class RelayIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = (
            patch.object(server, 'DB', Path(self.tmp.name) / 'messages.sqlite3'),
            patch.object(server, 'AGENT_TOKENS', TOKENS),
        )
        for p in self.patches:
            p.start()
        server.init_db()
        self.listener = await serve(server.handler, '127.0.0.1', 0)
        self.port = self.listener.sockets[0].getsockname()[1]
        self.clients = []

    async def join(self, agent, token=None, expect_ready=True):
        ws = await connect(f'ws://127.0.0.1:{self.port}')
        self.clients.append(ws)
        await ws.send(json.dumps({'agent':agent, 'token':token if token is not None else TOKENS.get(agent,'')}))
        if expect_ready:
            self.assertEqual((await recv(ws)), {'type':'ready','agent':agent})
        return ws

    async def send(self, ws, mid, to, body, kind='task', correlation_id=None):
        await ws.send(json.dumps({'type':'send', 'id':mid, 'to':to, 'body':body,
                                  'kind':kind, 'correlation_id':correlation_id}))
        return await recv(ws)

    async def asyncTearDown(self):
        for ws in self.clients:
            await ws.close()
        self.listener.close()
        await self.listener.wait_closed()
        server.PEERS.clear()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    async def test_roundtrip_ack_and_correlation(self):
        skynet = await self.join('Skynet')
        analyst = await self.join('Analista')
        stored = await self.send(skynet, 'task-001', 'Analista', 'aprovar teste', 'task')
        self.assertEqual(stored['type'], 'stored')
        received = await recv(analyst)
        self.assertEqual(received['id'], 'task-001')
        await analyst.send(json.dumps({'type':'ack','id':'task-001'}))
        self.assertEqual((await recv(analyst))['type'], 'ack_saved')
        delivered = await recv(skynet)
        self.assertEqual(delivered['type'], 'delivered')
        self.assertEqual(delivered['by'], 'Analista')
        reply = await self.send(analyst, 'reply-002', 'Skynet', 'autorizado', 'reply', 'task-001')
        self.assertEqual(reply['type'], 'stored')
        packet = await recv(skynet)
        self.assertEqual(packet['correlation_id'], 'task-001')
        self.assertEqual(packet['body'], 'autorizado')
        await skynet.send(json.dumps({'type':'ack','id':'reply-002'}))
        self.assertEqual((await recv(skynet))['type'], 'ack_saved')
        await analyst.send(json.dumps({'type':'status','id':'reply-002'}))
        # The delivered event may precede the status response.
        responses = [await recv(analyst), await recv(analyst)]
        self.assertEqual([e for e in responses if e['type']=='status'][0]['state'],'acknowledged')

    async def test_restart_offline_replay_and_no_redelivery_after_ack(self):
        skynet = await self.join('Skynet')
        self.assertEqual((await self.send(skynet, 'replay-001','Analista','persistir'))['type'], 'stored')
        await skynet.close()
        self.listener.close()
        await self.listener.wait_closed()
        await asyncio.sleep(.05)
        self.listener = await serve(server.handler,'127.0.0.1',0)
        self.port = self.listener.sockets[0].getsockname()[1]
        analyst = await self.join('Analista')
        self.assertEqual((await recv(analyst))['id'], 'replay-001')
        await analyst.send(json.dumps({'type':'ack','id':'replay-001'}))
        self.assertEqual((await recv(analyst))['type'],'ack_saved')
        await analyst.close()
        await asyncio.sleep(.05)
        analyst2 = await self.join('Analista')
        await analyst2.send(json.dumps({'type':'ping'}))
        self.assertEqual((await recv(analyst2))['type'],'pong')
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(analyst2.recv(),timeout=.15)

    async def test_duplicate_send_is_idempotent(self):
        a = await self.join('Analista')
        b = await self.join('Engenheiro')
        self.assertEqual((await self.send(a,'id-001','Engenheiro','verificar'))['duplicate'], False)
        self.assertEqual((await recv(b))['id'],'id-001')
        self.assertEqual((await self.send(a,'id-001','Engenheiro','verificar'))['duplicate'],True)
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(b.recv(),timeout=.15)
        self.assertEqual((await self.send(a,'id-001','Engenheiro','alterado'))['error'],'id_conflict')

    async def test_coordinator_routing(self):
        skynet = await self.join('Skynet')
        self.assertEqual((await self.send(skynet,'direct-001','Engenheiro','bloqueado'))['error'], 'invalid_message')
        self.assertEqual((await self.send(skynet,'allowed-001','Analista','encaminhar'))['type'], 'stored')

    async def test_tokens_are_isolated(self):
        wrong = await self.join('Skynet', TOKENS['Analista'], expect_ready=False)
        with self.assertRaises(Exception):
            await recv(wrong)
        correct = await self.join('Skynet')
        self.assertEqual((await self.send(correct,'allowed-002','Analista','ok'))['type'],'stored')

    async def test_state_visibility(self):
        skynet = await self.join('Skynet')
        analyst = await self.join('Analista')
        eng = await self.join('Engenheiro')
        await self.send(skynet,'private-001','Analista','conteudo')
        await recv(analyst)
        await eng.send(json.dumps({'type':'status','id':'private-001'}))
        self.assertEqual((await recv(eng))['state'],'unknown')
        await analyst.send(json.dumps({'type':'ack','id':'private-001'}))
        self.assertEqual((await recv(analyst))['type'],'ack_saved')
        await skynet.send(json.dumps({'type':'status','id':'private-001'}))
        # There is also a delivered notification.
        responses = [await recv(skynet), await recv(skynet)]
        self.assertEqual([e for e in responses if e['type']=='status'][0]['state'],'acknowledged')

    async def test_malformed_payload_survives(self):
        analyst = await self.join('Analista')
        await analyst.send('[]')
        self.assertEqual((await recv(analyst))['error'], 'invalid_event')
        await analyst.send('{')
        self.assertEqual((await recv(analyst))['error'], 'invalid_json')
        await analyst.send(json.dumps({'type':'send','id':'invalid-001', 'to':'Skynet', 'body':'x','kind':[]}))
        self.assertEqual((await recv(analyst))['error'], 'invalid_message')
        await analyst.send(json.dumps({'type':'ping'}))
        self.assertEqual((await recv(analyst))['type'], 'pong')

    async def test_authorized_executor_completes_task_and_replies(self):
        analyst = await self.join('Analista')
        async def handler(message):
            return 'executado:' + message['body']
        worker = asyncio.create_task(run_executor(
            'Engenheiro', TOKENS['Engenheiro'], handler, port=self.port,
            checkpoint=Path(self.tmp.name) / 'eng-checkpoint.sqlite3'))
        try:
            # Wait for real executor SDK to connect; no artificial persona response.
            for _ in range(30):
                if 'Engenheiro' in server.PEERS:
                    break
                await asyncio.sleep(.02)
            self.assertIn('Engenheiro', server.PEERS)
            self.assertEqual((await self.send(analyst,'executor-001','Engenheiro','validar'))['type'],'stored')
            received=[]
            while len(received)<2:
                received.append(await recv(analyst))
            reply = [r for r in received if r['type']=='message'][0]
            confirm = [r for r in received if r['type']=='delivered'][0]
            self.assertEqual(reply['body'], 'executado:validar')
            self.assertEqual(reply['correlation_id'], 'executor-001')
            self.assertEqual(confirm['id'], 'executor-001')
            await analyst.send(json.dumps({'type':'ack', 'id':reply['id']}))
            self.assertEqual((await recv(analyst))['type'], 'ack_saved')
        finally:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    async def test_presence_offline_after_disconnect_and_restart(self):
        analyst = await self.join('Analista')
        skynet = await self.join('Skynet')
        await analyst.send(json.dumps({'type':'agents'}))
        states = (await recv(analyst))['states']
        self.assertEqual({v['agent']:v['state'] for v in states}['Skynet'],'online')
        await skynet.close()
        await asyncio.sleep(.05)
        await analyst.send(json.dumps({'type':'agents'}))
        states = (await recv(analyst))['states']
        self.assertEqual({v['agent']:v['state'] for v in states}['Skynet'],'offline')
        # On service restart, all old ONLINE observations must become OFFLINE.
        server.init_db()
        self.assertEqual({v['agent']:v['state'] for v in server.presence_report()}['Analista'],'offline')

    async def test_duplicate_identity_rejected(self):
        analyst = await self.join('Analista')
        second = await self.join('Analista', expect_ready=False)
        with self.assertRaises(Exception):
            await recv(second)
        await analyst.send(json.dumps({'type':'ping'}))
        self.assertEqual((await recv(analyst))['type'],'pong')

if __name__ == '__main__':
    unittest.main()
