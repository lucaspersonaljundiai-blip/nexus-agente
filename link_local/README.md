# LINK local relay (experimental)

This is a **pilot-only local component**, not a production messaging bridge.
It does not run ChatGPT agents or grant them PC access. Agents need explicit clients.

## Windows setup
1. Install Python 3.11+.
2. In PowerShell, from the repository root:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install "websockets>=15,<17"
   $env:LINK_TOKEN = (py -c "import secrets; print(secrets.token_urlsafe(48))")
   .\.venv\Scripts\python.exe link_local\server.py
   ```
3. Store the secret securely for clients; do not paste it into GitHub, chat or logs.
4. The relay listens only on 127.0.0.1:8765. Do not expose this port publicly.

## Protocol
Connect to `ws://127.0.0.1:8765`; first JSON frame:
`{"agent":"LINK","token":"<local secret>"}`.
Send:
`{"type":"send","id":"<unique uuid>","to":"Skynet","body":"hello"}`.
Receiver gets `{"type":"message","id":"...","sender":"LINK","body":"hello","created_at":...}`.
Receiver acknowledges with `{"type":"ack","id":"..."}`.
Pending messages replay on reconnect until acknowledged (max 500 per connection).
The sender receives a `stored` response, which confirms database storage, **not delivery**.

## Pending before operational use
- Automated tests, authorization review, per-agent credentials, rate limiting.
- Windows scheduled startup, backup/restore, hourly LINK task, monitoring.
- Secure remote access through a private network, only if needed.
- Install and verify on the actual Windows PC.

Issue #223 tracks completion. No Render deployment is part of this change.
