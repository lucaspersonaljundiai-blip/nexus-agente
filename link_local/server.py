"""LINK local message relay. Pilot-only; binds loopback, no production integration."""
import asyncio
import json
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path

from websockets.asyncio.server import serve

DB = Path(os.environ.get("LINK_DB", "link-messages.sqlite3"))
HOST = "127.0.0.1"
PORT = int(os.environ.get("LINK_PORT", "8765"))
TOKEN = os.environ.get("LINK_TOKEN", "")  # legacy local test only\nAGENT_TOKENS = json.loads(os.environ.get("LINK_AGENT_TOKENS_JSON", "{}"))
CLIENTS = {}

def connect_db():
    db = sqlite3.connect(DB)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS messages(
        id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
        body TEXT NOT NULL, created_at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS receipts(
        agent TEXT NOT NULL, message_id TEXT NOT NULL,
        PRIMARY KEY(agent, message_id))""")
    db.commit()
    return db

async def handler(ws):
    # Authentication must precede any data access.
    try:
        hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        agent = hello.get("agent")
        expected = AGENT_TOKENS.get(agent) if isinstance(agent, str) else None\n        if not isinstance(expected, str) or len(expected) < 32 or not secrets.compare_digest(str(hello.get("token", "")), expected):
            await ws.close(code=1008, reason="unauthorized")
            return
        if not isinstance(agent, str) or not (1 <= len(agent) <= 40) or not agent.replace("_", "").isalnum():
            await ws.close(code=1008, reason="invalid agent")
            return
        CLIENTS.setdefault(agent, set()).add(ws)
        await ws.send(json.dumps({"type":"ready","agent":agent}))
        with connect_db() as db:
            pending = db.execute("""SELECT id,sender,body,created_at FROM messages
                WHERE recipient=? AND id NOT IN
                (SELECT message_id FROM receipts WHERE agent=?)
                ORDER BY created_at,id LIMIT 500""", (agent, agent)).fetchall()
        for mid, sender, body, created in pending:
            await ws.send(json.dumps({"type":"message","id":mid,"sender":sender,"body":body,"created_at":created}))
        async for raw in ws:
            try:
                event = json.loads(raw)
                if event.get("type") == "ack":
                    mid = event.get("id")
                    if not isinstance(mid, str):
                        continue
                    with connect_db() as db:
                        valid = db.execute("SELECT 1 FROM messages WHERE id=? AND recipient=?", (mid, agent)).fetchone()
                        if valid:
                            db.execute("INSERT OR IGNORE INTO receipts VALUES (?,?)", (agent, mid))
                            db.commit()
                elif event.get("type") == "send":
                    recipient, body = event.get("to"), event.get("body")
                    mid = event.get("id")
                    if not isinstance(recipient, str) or not recipient or len(recipient)>40 or not recipient.replace("_","").isalnum() or not isinstance(body, str) or len(body)>4096 or not isinstance(mid,str) or len(mid)>100:
                        await ws.send(json.dumps({"type":"error","error":"invalid_message"}))
                        continue
                    created = int(time.time())
                    with connect_db() as db:
                        db.execute("INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?)", (mid,agent,recipient,body,created))
                        row = db.execute("SELECT sender,recipient,body,created_at FROM messages WHERE id=?", (mid,)).fetchone()
                        db.commit()
                    if row[0] != agent or row[1] != recipient or row[2] != body:
                        await ws.send(json.dumps({"type":"error","error":"id_conflict"}))
                        continue
                    await ws.send(json.dumps({"type":"stored","id":mid}))
                    payload = json.dumps({"type":"message","id":mid,"sender":agent,"body":body,"created_at":row[3]})
                    for peer in tuple(CLIENTS.get(recipient, ())):
                        try:
                            await peer.send(payload)
                        except Exception:
                            pass
            except (ValueError, TypeError):
                await ws.send(json.dumps({"type":"error","error":"invalid_json"}))
    except (asyncio.TimeoutError, ValueError, TypeError):
        await ws.close(code=1008, reason="invalid handshake")
    finally:
        if "agent" in locals() and isinstance(agent, str):
            CLIENTS.get(agent, set()).discard(ws)

async def main():
    if len(TOKEN) < 32:
        raise SystemExit("Set LINK_TOKEN to a random secret of at least 32 characters")
    DB.parent.mkdir(parents=True, exist_ok=True)
    with connect_db():
        pass
    async with serve(handler, HOST, PORT, max_size=8192):
        print(f"LINK listening on {HOST}:{PORT} (local only)")
        await asyncio.Future()

if __name__ == "__main__":
    asyncio.run(main())
