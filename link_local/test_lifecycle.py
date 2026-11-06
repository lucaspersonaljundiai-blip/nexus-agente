"""Real loopback lifecycle tests; participants are callbacks, not ChatGPT chats."""
import asyncio
import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.server import serve
from websockets.asyncio.client import connect
from link_local import server, executor_sdk, coordinator_sdk

KEYS = {'Analista': 'a' * 48, 'Skynet': 's' * 48, 'Engenheiro': 'e' * 48}


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patches = [patch.object(server, 'DB', self.root / 'broker.sqlite3'),
                        patch.object(server, 'AGENT_TOKENS', KEYS)]
        for p in self.patches: p.start()
        server.init_db()
        self.listener = await serve(server.handler, '127.0.0.1', 0,
                                    max_size=server.MAX_FRAME_BYTES)
        self.port = self.listener.sockets[0].getsockname()[1]
        self.tasks, self.clients = [], []
        self.stop = asyncio.Event()

    async def asyncTearDown(self):
        for task in self.tasks: task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for ws in self.clients: await ws.close()
        self.listener.close()
        await self.listener.wait_closed()
        server.PEERS.clear(); server.DELIVERIES.clear()
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def start(self, role, callback=lambda _: 'done', token=None):
        if role == 'executor':
            coro = executor_sdk.run_forever('Skynet', token or KEYS['Skynet'], callback,
                port=self.port, checkpoint=self.root/'processed.sqlite3', stop=self.stop)
        else:
            coro = coordinator_sdk.run_forever_coordinator(token or KEYS['Analista'], callback,
                port=self.port, checkpoint=self.root/'routes.sqlite3', stop=self.stop)
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task

    async def online(self, agent):
        async with asyncio.timeout(2):
            while agent not in server.PEERS:
                await asyncio.sleep(.01)

    async def send(self, sender, dest, mid='job'):
        ws = await connect(f'ws://127.0.0.1:{self.port}', max_size=server.MAX_FRAME_BYTES)
        self.clients.append(ws)
        await ws.send(json.dumps({'agent': sender, 'token': KEYS[sender]}))
        self.assertEqual(json.loads(await ws.recv())['type'], 'ready')
        await ws.send(json.dumps({'type':'send', 'id':mid, 'to':dest, 'kind':'task', 'body':'synthetic'}))
        while json.loads(await ws.recv()).get('type') != 'stored': pass
        return ws

    async def test_executor_stop_interrupts_idle_connection(self):
        task = self.start('executor')
        await self.online('Skynet')
        self.stop.set()
        await asyncio.wait_for(asyncio.shield(task), .5)
        async with asyncio.timeout(1):
            while 'Skynet' in server.PEERS: await asyncio.sleep(.01)

    async def test_coordinator_stop_interrupts_idle_connection(self):
        task = self.start('coordinator')
        await self.online('Analista')
        self.stop.set()
        await asyncio.wait_for(asyncio.shield(task), .5)

    async def test_executor_invalid_credential_is_terminal(self):
        task = self.start('executor', token='x' * 48)
        with self.assertRaises(PermissionError):
            await asyncio.wait_for(asyncio.shield(task), .5)

    async def test_coordinator_invalid_credential_is_terminal(self):
        task = self.start('coordinator', token='x' * 48)
        with self.assertRaises(PermissionError):
            await asyncio.wait_for(asyncio.shield(task), .5)

    async def test_executor_callback_permission_failure_not_retried(self):
        calls = []
        def failed(message):
            calls.append(message['id'])
            raise PermissionError('private callback detail')
        task = self.start('executor', failed)
        await self.online('Skynet')
        await self.send('Analista', 'Skynet')
        with self.assertRaises(RuntimeError) as cm:
            await asyncio.wait_for(asyncio.shield(task), .5)
        self.assertNotIn('private callback detail', str(cm.exception))
        self.assertEqual(calls, ['job'])
        self.assertEqual(server.state_for('Analista','job'), 'stored')

    async def test_coordinator_callback_timeout_not_retried(self):
        calls = []
        async def failed(message):
            calls.append(message['id'])
            raise asyncio.TimeoutError('private callback detail')
        task = self.start('coordinator', failed)
        await self.online('Analista')
        await self.send('Skynet', 'Analista')
        with self.assertRaises(RuntimeError) as cm:
            await asyncio.wait_for(asyncio.shield(task), .5)
        self.assertNotIn('private callback detail', str(cm.exception))
        self.assertEqual(calls, ['job'])
        self.assertEqual(server.state_for('Skynet','job'), 'stored')

    async def test_stop_already_set_opens_no_connection(self):
        self.stop.set()
        await asyncio.wait_for(self.start('executor'), .5)
        await asyncio.wait_for(self.start('coordinator'), .5)
        self.assertEqual(server.PEERS, {})
        self.assertFalse((self.root/'processed.sqlite3').exists())
        self.assertFalse((self.root/'routes.sqlite3').exists())

    async def test_external_cancellation_cleans_connection(self):
        task = self.start('executor')
        await self.online('Skynet')
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        async with asyncio.timeout(1):
            while 'Skynet' in server.PEERS: await asyncio.sleep(.01)
        self.assertNotIn('Skynet', server.DELIVERIES)

    async def test_stop_cancels_cooperative_callback_without_false_ack(self):
        entered, cleaned = asyncio.Event(), asyncio.Event()
        async def waiting(_):
            entered.set()
            try: await asyncio.Event().wait()
            finally: cleaned.set()
        task = self.start('executor', waiting)
        await self.online('Skynet')
        await self.send('Analista', 'Skynet', 'cancelled-task')
        await asyncio.wait_for(entered.wait(), 1)
        self.stop.set()
        await asyncio.wait_for(task, .5)
        self.assertTrue(cleaned.is_set())
        self.assertEqual(server.state_for('Analista', 'cancelled-task'), 'stored')
        self.assertIsNone(executor_sdk.checkpoint_get(self.root/'processed.sqlite3', 'cancelled-task'))

    async def test_callback_network_exception_is_not_transport_retry(self):
        calls = []
        async def failed(message):
            calls.append(message['id'])
            raise ConnectionResetError(errno.ECONNRESET, 'private callback error')
        task = self.start('executor', failed)
        await self.online('Skynet')
        await self.send('Analista', 'Skynet', 'callback-network-error')
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(task, .5)
        self.assertEqual(calls, ['callback-network-error'])
        self.assertEqual(server.state_for('Analista', 'callback-network-error'), 'stored')

    async def test_unwritable_checkpoint_is_terminal(self):
        with patch.object(executor_sdk, 'prepare', side_effect=PermissionError('checkpoint inaccessible')):
            task = self.start('executor')
            with self.assertRaises(PermissionError):
                await asyncio.wait_for(task, .5)
        self.assertEqual(server.PEERS, {})

    async def test_executor_reconnects_after_listener_restart(self):
        calls = []
        async def compute(message):
            calls.append(message['id'])
            return 'completed synthetic work'
        task = self.start('executor', compute)
        await self.online('Skynet')
        self.listener.close()
        await self.listener.wait_closed()
        server.init_db()
        server.store('Analista', {'id':'offline-executor','to':'Skynet','kind':'task','body':'test'})
        self.listener = await serve(server.handler, '127.0.0.1', self.port,
                                    max_size=server.MAX_FRAME_BYTES)
        async with asyncio.timeout(4):
            while server.state_for('Analista', 'offline-executor') != 'acknowledged':
                await asyncio.sleep(.01)
        self.assertEqual(calls, ['offline-executor'])
        with server.database() as db:
            row = db.execute("SELECT body,correlation_id FROM messages WHERE kind='reply'").fetchone()
        self.assertEqual(row, ('completed synthetic work', 'offline-executor'))
        self.stop.set()
        await asyncio.wait_for(task, .5)

    async def test_coordinator_reconnects_after_listener_restart(self):
        calls = []
        async def decide(message):
            calls.append(message['id'])
            return 'authorized synthetic answer'
        task = self.start('coordinator', decide)
        await self.online('Analista')
        self.listener.close()
        await self.listener.wait_closed()
        server.init_db()
        server.store('Skynet', {'id':'offline-coordinator','to':'Analista','kind':'task','body':'test'})
        self.listener = await serve(server.handler, '127.0.0.1', self.port,
                                    max_size=server.MAX_FRAME_BYTES)
        async with asyncio.timeout(4):
            while server.state_for('Skynet', 'offline-coordinator') != 'acknowledged':
                await asyncio.sleep(.01)
        self.assertEqual(calls, ['offline-coordinator'])
        self.stop.set()
        await asyncio.wait_for(task, .5)

    async def test_duplicate_identity_rejected_without_displacing_live_executor(self):
        first = self.start('executor')
        await self.online('Skynet')
        peer = server.PEERS['Skynet']
        duplicate = self.start('executor')
        with self.assertRaises(PermissionError):
            await asyncio.wait_for(duplicate, .5)
        self.assertIs(server.PEERS['Skynet'], peer)
        self.assertFalse(first.done())
        self.stop.set()
        await asyncio.wait_for(first, .5)

    async def test_stop_interrupts_connection_refused_backoff(self):
        self.listener.close()
        await self.listener.wait_closed()
        task = self.start('executor')
        await asyncio.sleep(.1)
        self.stop.set()
        await asyncio.wait_for(task, .5)
        self.assertEqual(server.PEERS, {})

    async def test_executor_reconnect_reuses_saved_result_before_reply(self):
        calls = []
        async def completed(message):
            calls.append(message['id'])
            await server.PEERS['Skynet'].close(code=1011, reason='synthetic outage')
            return 'persisted result'
        task = self.start('executor', completed)
        await self.online('Skynet')
        await self.send('Analista', 'Skynet', 'result-before-outage')
        async with asyncio.timeout(4):
            while server.state_for('Analista','result-before-outage') != 'acknowledged':
                await asyncio.sleep(.01)
        self.assertEqual(calls, ['result-before-outage'])
        with server.database() as db:
            count = db.execute("SELECT COUNT(*) FROM messages WHERE kind='reply' AND correlation_id=?",
                               ('result-before-outage',)).fetchone()[0]
        self.assertEqual(count, 1)
        self.stop.set()
        await asyncio.wait_for(task, .5)

    async def test_coordinator_reconnect_reuses_saved_decision_before_reply(self):
        calls = []
        async def decided(message):
            calls.append(message['id'])
            await server.PEERS['Analista'].close(code=1011, reason='synthetic outage')
            return 'persisted decision'
        task = self.start('coordinator', decided)
        await self.online('Analista')
        await self.send('Skynet', 'Analista', 'decision-before-outage')
        async with asyncio.timeout(4):
            while server.state_for('Skynet','decision-before-outage') != 'acknowledged':
                await asyncio.sleep(.01)
        self.assertEqual(calls, ['decision-before-outage'])
        with server.database() as db:
            count = db.execute("SELECT COUNT(*) FROM messages WHERE kind='reply' AND correlation_id=?",
                               ('decision-before-outage',)).fetchone()[0]
        self.assertEqual(count, 1)
        self.stop.set()
        await asyncio.wait_for(task, .5)
