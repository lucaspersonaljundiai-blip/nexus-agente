"""Control responses must not consume or masquerade as queued application work."""
import argparse
import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from websockets.asyncio.server import serve
from link_local import server, client

KEYS = {'Analista': 'a' * 48, 'Skynet': 's' * 48}

class CliControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(server, 'DB', Path(self.tmp.name)/'messages.sqlite3'),
                        patch.object(server, 'AGENT_TOKENS', KEYS)]
        for p in self.patches: p.start()
        server.init_db()
        self.listener = await serve(server.handler, '127.0.0.1', 0, max_size=server.MAX_FRAME_BYTES)
        self.port = self.listener.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.listener.close()
        await self.listener.wait_closed()
        server.PEERS.clear(); server.DELIVERIES.clear()
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    async def call(self, agent, command):
        args = argparse.Namespace(agent=agent, command=command, port=self.port)
        out = io.StringIO()
        with patch.dict('os.environ', {'LINK_AGENT_TOKEN': KEYS[agent]}), contextlib.redirect_stdout(out):
            await client.cli(args)
        return json.loads(out.getvalue())

    async def test_ping_returns_pong_with_pending_tasks_without_ack(self):
        server.store('Skynet', {'id':'pending-ping','to':'Analista','kind':'task','body':'not processed'})
        result = await self.call('Analista','ping')
        self.assertEqual(result.get('type'), 'pong')
        self.assertEqual(server.state_for('Skynet','pending-ping'), 'stored')

    async def test_agents_returns_registry_with_pending_tasks_without_ack(self):
        server.store('Skynet', {'id':'pending-agents','to':'Analista','kind':'task','body':'not processed'})
        result = await self.call('Analista','agents')
        self.assertEqual(result.get('type'), 'agents')
        self.assertEqual(server.state_for('Skynet','pending-agents'), 'stored')

    async def test_agents_permission_error_is_not_success(self):
        with self.assertRaises(SystemExit) as e:
            await self.call('Skynet','agents')
        self.assertEqual(e.exception.code, 2)

    async def test_control_wait_has_global_deadline(self):
        class BusySocket:
            async def recv(self):
                await asyncio.sleep(.005)
                return json.dumps({'type':'message','id':'pending','body':'keep waiting'})
        with self.assertRaises(asyncio.TimeoutError):
            await client.wait_for_control(BusySocket(), 'pong', timeout=.03)
