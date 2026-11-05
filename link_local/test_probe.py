"""Probe integration tests over real loopback sockets, not Windows evidence."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from link_local import server, probe

KEYS={'Analista':'a'*48, 'LINKHealth':'h'*48}


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patches=[patch.object(server,'DB',Path(self.tmp.name)/'db.sqlite3'),
                      patch.object(server,'AGENT_TOKENS',KEYS),
                      patch.object(probe,'load_tokens',lambda:dict(KEYS))]
        for p in self.patches: p.start()
        server.init_db()
        self.listener=await serve(server.handler,'127.0.0.1',0,max_size=server.MAX_FRAME_BYTES)
        self.port_patch=patch.object(probe,'PORT',self.listener.sockets[0].getsockname()[1])
        self.port_patch.start()

    async def asyncTearDown(self):
        self.listener.close(); await self.listener.wait_closed()
        server.PEERS.clear(); server.DELIVERIES.clear()
        self.port_patch.stop()
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    async def test_live_ping_does_not_enqueue_health_notice(self):
        result=await probe.probe()
        self.assertEqual(result,{'status':'broker_reachable','real_agents_verified':False})
        with server.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM heartbeats').fetchone()[0],0)

    async def test_probe_does_not_ack_pending_application_work(self):
        server.store('Analista', {'id':'waiting','to':'LINKHealth','kind':'task','body':'do not process'})
        self.assertEqual((await probe.probe())['status'],'broker_reachable')
        self.assertEqual(server.state_for('Analista','waiting'),'stored')
        with server.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM acknowledgements').fetchone()[0],0)

    async def test_wrong_secret_is_not_live_success(self):
        with patch.object(probe,'load_tokens',lambda:{'Analista':KEYS['Analista'],'LINKHealth':'x'*48}):
            with self.assertRaises(ConnectionClosed): await probe.probe()


if __name__=='__main__': unittest.main()
