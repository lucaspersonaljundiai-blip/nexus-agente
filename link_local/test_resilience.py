"""Regression tests with actual loopback sockets, not real ChatGPT identities."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from link_local import server
from link_local.coordinator_sdk import run_coordinator

KEYS = {'Analista': 'a' * 48, 'Skynet': 's' * 48, 'Engenheiro': 'e' * 48}


class ResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(server, 'DB', Path(self.tmp.name) / 'broker.sqlite3')
        self.key_patch = patch.object(server, 'AGENT_TOKENS', KEYS)
        self.db_patch.start()
        self.key_patch.start()
        server.init_db()
        self.listener = await serve(server.handler, '127.0.0.1', 0,
                                    max_size=getattr(server, 'MAX_FRAME_BYTES', 8192))
        self.port = self.listener.sockets[0].getsockname()[1]
        self.clients, self.workers = [], []

    async def asyncTearDown(self):
        for task in self.workers:
            task.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        for ws in self.clients:
            await ws.close()
        self.listener.close()
        await self.listener.wait_closed()
        server.PEERS.clear()
        self.key_patch.stop()
        self.db_patch.stop()
        self.tmp.cleanup()

    async def recv(self, ws):
        return json.loads(await asyncio.wait_for(ws.recv(), 2))

    async def join(self, agent):
        ws = await connect(f'ws://127.0.0.1:{self.port}',
                           max_size=getattr(server, 'MAX_FRAME_BYTES', 8192))
        self.clients.append(ws)
        await ws.send(json.dumps({'agent': agent, 'token': KEYS[agent]}))
        self.assertEqual(await self.recv(ws), {'type': 'ready', 'agent': agent})
        return ws

    async def until(self, ws, expected_type, mid):
        for _ in range(2000):
            event = await self.recv(ws)
            if event.get('type') == expected_type and event.get('id') == mid:
                return event
        self.fail('Expected event was not received')

    async def test_backlog_over_500_drains_without_reconnecting(self):
        total = 525
        for i in range(total):
            err, _, _ = server.store('Analista', {'id': f'queued-{i:04d}', 'to': 'Skynet',
                                                'kind': 'task', 'body': 'non-sensitive'})
            self.assertIsNone(err)
        ws = await self.join('Skynet')
        received, confirmed = set(), set()
        while len(confirmed) < total:
            evt = await self.recv(ws)
            if evt['type'] == 'message':
                self.assertNotIn(evt['id'], received)
                received.add(evt['id'])
                await ws.send(json.dumps({'type': 'ack', 'id': evt['id']}))
            elif evt['type'] == 'ack_saved':
                confirmed.add(evt['id'])
        self.assertEqual(len(received), total)
        self.assertEqual(server.pending_for('Skynet'), [])

    async def test_full_length_unicode_roundtrip(self):
        a, b = await self.join('Analista'), await self.join('Skynet')
        body = '\U0001f6f0' * 4096
        await a.send(json.dumps({'type': 'send', 'id': 'unicode-1', 'to': 'Skynet',
                                 'kind': 'task', 'body': body}))
        self.assertEqual((await self.recv(a))['type'], 'stored')
        message = await self.recv(b)
        self.assertEqual(message['body'], body)
        await b.send(json.dumps({'type': 'ack', 'id': 'unicode-1'}))
        await self.until(b, 'ack_saved', 'unicode-1')
        self.assertEqual(server.state_for('Analista', 'unicode-1'), 'acknowledged')

    async def test_unmatched_reply_does_not_stop_coordinator(self):
        s = await self.join('Skynet')
        coordinator = asyncio.create_task(run_coordinator(
            KEYS['Analista'], lambda _: 'processed', port=self.port,
            checkpoint=Path(self.tmp.name) / 'routes.sqlite3'))
        self.workers.append(coordinator)
        for _ in range(100):
            if 'Analista' in server.PEERS:
                break
            await asyncio.sleep(.01)
        await s.send(json.dumps({'type': 'send', 'id': 'bad-reply', 'to': 'Analista',
                                 'kind': 'reply', 'correlation_id': 'unknown-task',
                                 'body': 'must not be treated as a task result'}))
        await self.until(s, 'rejected', 'bad-reply')
        self.assertFalse(coordinator.done())
        self.assertEqual(server.state_for('Skynet', 'bad-reply'), 'rejected')
        # Rejection must NOT count as a processing ACK.
        with server.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM acknowledgements WHERE message_id=?',
                                        ('bad-reply',)).fetchone()[0], 0)
        await s.send(json.dumps({'type': 'send', 'id': 'valid-task', 'to': 'Analista',
                                 'kind': 'task', 'body': 'please process'}))
        while True:
            evt = await self.recv(s)
            if evt['type'] == 'message' and evt.get('correlation_id') == 'valid-task':
                self.assertEqual(evt['body'], 'processed')
                break

    async def test_only_recipient_can_reject_and_cannot_ack_rejection(self):
        a, s = await self.join('Analista'), await self.join('Skynet')
        await s.send(json.dumps({'type': 'send', 'id': 'reject-1', 'to': 'Analista',
                                 'kind': 'reply', 'body': 'unmatched'}))
        await self.until(s, 'stored', 'reject-1')
        await self.until(a, 'message', 'reject-1')
        await s.send(json.dumps({'type': 'reject', 'id': 'reject-1', 'reason': 'unmatched_reply'}))
        self.assertEqual((await self.recv(s))['type'], 'error')
        self.assertEqual(server.state_for('Skynet', 'reject-1'), 'stored')
        await a.send(json.dumps({'type': 'reject', 'id': 'reject-1', 'reason': 'unmatched_reply'}))
        await self.until(a, 'reject_saved', 'reject-1')
        await a.send(json.dumps({'type': 'ack', 'id': 'reject-1'}))
        self.assertEqual((await self.recv(a))['type'], 'error')
        self.assertEqual(server.state_for('Skynet', 'reject-1'), 'rejected')

    async def test_delivery_window_is_bounded_and_refills_after_ack(self):
        count = server.MAX_INFLIGHT + 5
        for i in range(count):
            server.store('Analista', {'id': f'window-{i:04d}', 'to': 'Skynet', 'body': 'notice'})
        ws = await self.join('Skynet')
        seen = [await self.recv(ws) for _ in range(server.MAX_INFLIGHT)]
        self.assertTrue(all(e['type'] == 'message' for e in seen))
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(ws.recv(), .1)
        self.assertEqual(len(server.DELIVERIES['Skynet'].inflight), server.MAX_INFLIGHT)
        await ws.send(json.dumps({'type': 'ack', 'id': seen[0]['id']}))
        events = [await self.recv(ws), await self.recv(ws)]
        self.assertEqual({e['type'] for e in events}, {'ack_saved', 'message'})
        next_message = next(e for e in events if e['type'] == 'message')
        self.assertNotIn(next_message['id'], {e['id'] for e in seen})

    async def test_rejection_persists_after_listener_restart(self):
        server.store('Skynet', {'id': 'persist-reject', 'to': 'Analista',
                               'kind': 'reply', 'body': 'unmatched'})
        ok, _ = server.save_rejection('Analista', 'persist-reject', 'unmatched_reply')
        self.assertTrue(ok)
        self.listener.close()
        await self.listener.wait_closed()
        server.init_db()
        self.listener = await serve(server.handler, '127.0.0.1', 0,
                                    max_size=server.MAX_FRAME_BYTES)
        self.port = self.listener.sockets[0].getsockname()[1]
        ws = await self.join('Analista')
        await ws.send(json.dumps({'type': 'ping'}))
        self.assertEqual((await self.recv(ws))['type'], 'pong')
        self.assertEqual(server.state_for('Skynet', 'persist-reject'), 'rejected')
        self.assertEqual(server.pending_for('Analista'), [])
        self.assertFalse(server.save_ack('Analista', 'persist-reject')[0])
