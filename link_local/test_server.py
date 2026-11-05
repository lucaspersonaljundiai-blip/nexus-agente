"""Integration tests for the LINK local relay; no external network required."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from link_local import server

SECRET = "test-token-" + "x" * 40\nTOKENS = {"LINK": SECRET, "Skynet": "skynet-" + "y" * 40, "intruder": "intruder-" + "z" * 40}

async def join(port, agent, token=None):\n    token = TOKENS.get(agent, "") if token is None else token
    ws = await connect(f"ws://127.0.0.1:{port}")
    await ws.send(json.dumps({"agent": agent, "token": token}))
    if token == SECRET:
        assert (await read(ws))["type"] == "ready"
    return ws

async def read(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(server, "DB", Path(self.tmp.name) / "messages.sqlite3")
        self.token_patch = patch.object(server, "AGENT_TOKENS", TOKENS)
        self.db_patch.start()
        self.token_patch.start()
        with server.connect_db():
            pass
        self.listener = await serve(server.handler, "127.0.0.1", 0)
        self.port = self.listener.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.listener.close()
        await self.listener.wait_closed()
        server.CLIENTS.clear()
        self.token_patch.stop()
        self.db_patch.stop()
        self.tmp.cleanup()

    async def test_send_ack_and_no_replay(self):
        a = await join(self.port, "LINK")
        b = await join(self.port, "Skynet")
        await a.send(json.dumps({"type":"send","id":"one","to":"Skynet","body":"hello"}))
        self.assertEqual((await read(a))["type"], "stored")
        msg = await read(b)
        self.assertEqual(msg["body"], "hello")
        await b.send(json.dumps({"type":"ack","id":"one"}))
        # Ensure the acknowledgement was processed before reconnecting.
        await b.send(json.dumps({"type":"send","id":"barrier","to":"LINK","body":"ok"}))
        self.assertEqual((await read(b))["type"], "stored")
        await b.close()
        b2 = await join(self.port, "Skynet")
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(b2.recv(), timeout=0.15)
        await b2.close()
        await a.close()

    async def test_offline_replay_and_idempotence(self):
        a = await join(self.port, "LINK")
        payload = {"type":"send","id":"same","to":"Skynet","body":"queued"}
        await a.send(json.dumps(payload))
        self.assertEqual((await read(a))["type"], "stored")
        await a.send(json.dumps(payload))
        self.assertEqual((await read(a))["type"], "stored")
        b = await join(self.port, "Skynet")
        self.assertEqual((await read(b))["id"], "same")
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(b.recv(), timeout=0.15)
        await b.close()
        await a.close()

    async def test_agent_cannot_impersonate_another(self):\n        ws = await join(self.port, "Skynet", TOKENS["LINK"])\n        with self.assertRaises(Exception):\n            await asyncio.wait_for(ws.recv(), timeout=2)\n        await ws.close()\n\n    async def test_unauthorized_rejected(self):
        ws = await join(self.port, "intruder", "wrong")
        with self.assertRaises(Exception):
            await asyncio.wait_for(ws.recv(), timeout=2)
        await ws.close()

    async def test_id_conflict_rejected(self):
        a = await join(self.port, "LINK")
        await a.send(json.dumps({"type":"send","id":"same","to":"Skynet","body":"a"}))
        self.assertEqual((await read(a))["type"], "stored")
        await a.send(json.dumps({"type":"send","id":"same","to":"Skynet","body":"b"}))
        self.assertEqual((await read(a))["error"], "id_conflict")
        await a.close()

if __name__ == "__main__":
    unittest.main()
