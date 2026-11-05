# NEXUS LINK — Test evidence (2026-11-05)

## Validated implementation

- Python 3.13.5, websockets 16.0, Linux isolation/container (not the owner's Windows PC).
- Command: `python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -q`
- Result: `Ran 10 tests ... OK`.
- Command: `python local_smoke.py`
- Result: `PASS: separate processes, offline replay across broker restart, persistent ACK, hourly heartbeat`.
- The cross-process smoke test spawned real independent OS processes for the WebSocket server, sender and recipient CLI. It restarted the broker and checked that an offline message was replayed, acknowledged and queryable.
- The SDK test executed a trusted callback in a running executor adapter, then sent a correlated reply and ACK. This was test code, **not** one of the original ChatGPT agents.

## Functionality tested

- Two-way local WebSocket frames via authenticating clients.
- Individual credential rejection for agent impersonation.
- Through-Analista routing and prohibition of direct Skynet-to-Engenheiro communication.
- SQLite persistence, offline replay following full broker process restart.
- Durable ACKs, idempotent message IDs and conflict rejection.
- Correlation IDs and callback-triggered replies.
- Visibility restrictions and online/offline presence recovery.
- Handling malformed events without terminating the broker.
- Local hourly heartbeat code reachable through actual WebSocket ping.

## Explicitly NOT validated

- Windows PowerShell installer, scheduled task creation, startup after PC reboot, actual hourly execution under Task Scheduler.
- Direct connection to real ChatGPT chats of Skynet, Analista, Engenheiro etc.; no API for those chats was available in this session.
- Any production Render / Meta / Google integration.
- Storage encryption and handling of sensitive or patient data. Pilot is restricted to non-sensitive test messages.
- External network access (broker intentionally binds only to loopback).

## SHA-256 of validated local files

| File | SHA-256 |
|---|---|
| server.py | 56e228cb9e65ebb5246f49592fd6df377c36fc3c6e83f117b040a5a57b6e45ba |
| test_server.py | 58cf6c789d5bdd514ef8c2a438e76a0cf4ab36eb6e5aefce2417a4c7acff151c |
| executor_sdk.py | 5aff543a2b4fa7fdaef559e7a2a174792505b7ec68baa7192430874932fc1bea |
| install-windows.ps1 | 1d1bad1e7dc9dccc3fd5e6dd6783286e81ae3e8e79920af46adca6cf1a85938a |

The linked PR remains a draft pending Windows execution and security approval. No claims of ChatGPT-agent integration are made from the transport smoke test.
