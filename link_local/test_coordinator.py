"""Coordinator-adapter integration; agents here are test transports, not ChatGPT chats."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from link_local import server, heartbeat
from link_local.coordinator_sdk import run_coordinator, checkpoint_route, route_id, init_checkpoint
from link_local.executor_sdk import run_executor

TOKENS = {
    'Analista': 'analista-' + 'a' * 40,
    'Skynet': 'skynet-' + 'b' * 40,
    'Engenheiro': 'engenheiro-' + 'c' * 40,
    'LINKHealth': 'linkhealth-' + 'd' * 40,
}


async def next_event(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=3))


class CoordinatorIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(server, 'DB', Path(self.tmp.name) / 'message.sqlite3')
        self.keys_patch = patch.object(server, 'AGENT_TOKENS', TOKENS)
        self.db_patch.start()
        self.keys_patch.start()
        server.init_db()
        self.service = await serve(server.handler, '127.0.0.1', 0)
        self.port = self.service.sockets[0].getsockname()[1]
        self.clients = []
        self.workers = []

    async def asyncTearDown(self):
        for task in self.workers:
            task.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        for client in self.clients:
            await client.close()
        self.service.close()
        await self.service.wait_closed()
        server.PEERS.clear()
        self.keys_patch.stop()
        self.db_patch.stop()
        self.tmp.cleanup()

    async def connect_agent(self, name):
        ws = await connect(f'ws://127.0.0.1:{self.port}')
        self.clients.append(ws)
        await ws.send(json.dumps({'agent': name, 'token': TOKENS[name]}))
        self.assertEqual(await next_event(ws), {'type': 'ready', 'agent': name})
        return ws

    async def await_presence(self, name):
        for _ in range(70):
            if name in server.PEERS:
                return
            await asyncio.sleep(.02)
        self.fail(f'{name} did not connect')

    async def test_skynet_analista_engenheiro_roundtrip(self):
        skynet = await self.connect_agent('Skynet')

        async def decide(message):
            self.assertEqual(message['sender'], 'Skynet')
            return ('Engenheiro', 'avaliar:' + message['body'])

        async def execute(message):
            self.assertEqual(message['sender'], 'Analista')
            return 'feito:' + message['body']

        analyst = asyncio.create_task(run_coordinator(
            TOKENS['Analista'], decide, port=self.port,
            checkpoint=Path(self.tmp.name) / 'analyst.sqlite3'))
        engineer = asyncio.create_task(run_executor(
            'Engenheiro', TOKENS['Engenheiro'], execute, port=self.port,
            checkpoint=Path(self.tmp.name) / 'eng.sqlite3'))
        self.workers.extend([analyst, engineer])
        await self.await_presence('Analista')
        await self.await_presence('Engenheiro')
        await skynet.send(json.dumps({'type':'send','id':'original-001',
            'to':'Analista','kind':'task','body':'revisar PR'}))
        self.assertEqual((await next_event(skynet))['type'], 'stored')
        received = []
        while not any(evt.get('type') == 'message' for evt in received):
            received.append(await next_event(skynet))
        result = next(evt for evt in received if evt.get('type') == 'message')
        self.assertEqual(result['body'], 'feito:avaliar:revisar PR')
        self.assertEqual(result['correlation_id'], 'original-001')
        self.assertEqual(result['sender'], 'Analista')
        await skynet.send(json.dumps({'type': 'ack', 'id': result['id']}))
        self.assertEqual((await next_event(skynet))['type'], 'ack_saved')
        with closing(sqlite3.connect(Path(self.tmp.name) / 'message.sqlite3')) as db:
            original = db.execute('''SELECT a.message_id FROM acknowledgements a
                WHERE a.message_id=?''', ('original-001',)).fetchone()
            self.assertIsNotNone(original)
            replies = db.execute("SELECT COUNT(*) FROM messages WHERE kind='reply'").fetchone()[0]
            self.assertEqual(replies, 2)
        self.assertFalse(analyst.done())
        self.assertFalse(engineer.done())

    async def test_analista_direct_answer_is_checkpointed(self):
        skynet = await self.connect_agent('Skynet')
        decisions = []

        async def decide(message):
            decisions.append(message['id'])
            return 'ok:sem encaminhamento'

        worker = asyncio.create_task(run_coordinator(
            TOKENS['Analista'], decide, port=self.port,
            checkpoint=Path(self.tmp.name) / 'analyst.sqlite3'))
        self.workers.append(worker)
        await self.await_presence('Analista')
        await skynet.send(json.dumps({'type':'send','id':'direct-answer-1',
            'to':'Analista','kind':'task','body':'responder'}))
        received = []
        while not any(evt.get('type') == 'message' for evt in received):
            received.append(await next_event(skynet))
        answer = next(evt for evt in received if evt.get('type') == 'message')
        self.assertEqual(answer['body'], 'ok:sem encaminhamento')
        self.assertEqual(answer['correlation_id'], 'direct-answer-1')
        self.assertEqual(decisions, ['direct-answer-1'])
        with closing(sqlite3.connect(Path(self.tmp.name) / 'analyst.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM routes').fetchone()[0], 1)

    async def test_analista_resumes_checkpoint_without_redeciding(self):
        skynet = await self.connect_agent('Skynet')
        engineer = await self.connect_agent('Engenheiro')
        await skynet.send(json.dumps({'type':'send','id':'checkpoint-001',
            'to':'Analista','kind':'task','body':'original'}))
        self.assertEqual((await next_event(skynet))['type'], 'stored')
        checkpoint = Path(self.tmp.name) / 'analyst.sqlite3'
        init_checkpoint(checkpoint)
        checkpoint_route(checkpoint, 'checkpoint-001', 'Skynet', 'Engenheiro',
                         'persisted delegation', route_id('analista-route','checkpoint-001'))
        def cannot_redecide(_):
            self.fail('Analista must use its persisted decision')
        analyst = asyncio.create_task(run_coordinator(
            TOKENS['Analista'], cannot_redecide, port=self.port, checkpoint=checkpoint))
        self.workers.append(analyst)
        self.assertEqual((await next_event(engineer))['body'], 'persisted delegation')
        delivered = await next_event(skynet)
        self.assertEqual(delivered['type'], 'delivered')
        self.assertFalse(analyst.done())

    async def test_structured_audit_excludes_message_content(self):
        skynet = await self.connect_agent('Skynet')
        analista = await self.connect_agent('Analista')
        payload = {'type':'send','id':'audit-001','to':'Analista',
                   'kind':'notice','body':'private-test-sentinel'}
        await skynet.send(json.dumps(payload))
        self.assertEqual((await next_event(skynet))['type'], 'stored')
        self.assertEqual((await next_event(analista))['id'], 'audit-001')
        await skynet.send(json.dumps(payload))
        self.assertTrue((await next_event(skynet))['duplicate'])
        await analista.send(json.dumps({'type':'ack','id':'audit-001'}))
        self.assertEqual((await next_event(analista))['type'], 'ack_saved')
        with closing(sqlite3.connect(Path(self.tmp.name) / 'message.sqlite3')) as db:
            events = db.execute('SELECT event,agent,message_id FROM audit_events').fetchall()
        self.assertEqual(sum(e[0]=='message_stored' for e in events), 1)
        self.assertEqual(sum(e[0]=='message_acknowledged' for e in events), 1)
        self.assertNotIn('private-test-sentinel', json.dumps(events))
        self.assertNotIn(TOKENS['Analista'], json.dumps(events))

    async def test_hourly_link_notices_are_durable_and_deduplicated(self):
        with (patch.object(heartbeat, 'PORT', self.port),
              patch.object(heartbeat, 'DB', Path(self.tmp.name) / 'message.sqlite3'),
              patch.object(heartbeat, 'load_tokens', return_value=TOKENS)):
            first = await heartbeat.verify_and_notify(now=1793908800)
            second = await heartbeat.verify_and_notify(now=1793908800)
        self.assertEqual(first['status'], 'broker_reachable')
        self.assertFalse(first['duplicate'])
        self.assertTrue(second['duplicate'])
        analyst = await self.connect_agent('Analista')
        msg = await next_event(analyst)
        self.assertEqual(msg['id'], first['notice_id'])
        self.assertEqual(msg['sender'], 'LINKHealth')
        self.assertEqual(msg['kind'], 'notice')
        await analyst.send(json.dumps({'type': 'ack', 'id': msg['id']}))
        self.assertEqual((await next_event(analyst))['type'], 'ack_saved')
        await analyst.close()
        await asyncio.sleep(.05)
        again = await self.connect_agent('Analista')
        await again.send(json.dumps({'type': 'ping'}))
        self.assertEqual((await next_event(again))['type'], 'pong')


if __name__ == '__main__':
    unittest.main()
