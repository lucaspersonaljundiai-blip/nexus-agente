# NEXUS LINK — Test evidence (2026-11-05)

## Validated implementation

- Python 3.13.5, websockets 16.0, Linux isolation/container (not the owner's Windows PC).
- Command: `python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -q`
- Result: `Ran 15 tests ... OK`.
- Command: `python local_smoke.py` (plus `python handoff_smoke.py`)
- Result: `PASS: independent processes, reboot replay, persistent ACK, bounded executor callback/reply, heartbeat`.
- The cross-process smoke test spawned independent OS processes for the broker, CLI clients and a bounded execution fixture. It restarted the broker, checked offline replay/ACK, then verified that the fixture computed a SHA-256 result, replied with correlation ID and ACKed its task.
- The SDK test executed a trusted callback in a running executor adapter; the separate-process fixture executed only a fixed safe computation. Both were test code, **not** the real ChatGPT agents.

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
| executor_sdk.py | aca20c4c3a5d4d22b0301ad19b19da31dbe50474d7ce8cab3734083d9dbecd2d |
| install-windows.ps1 | f622d0b444a5a531a4fca7d086a9b21ee3bbd067abbb87da5bc826fc331b3fd4 |

The linked PR remains a draft pending Windows execution and security approval. No claims of ChatGPT-agent integration are made from the transport smoke test.

## Integration inventory

Existing unmerged draft PRs #108/#111/#114/#116–#120/#132 already include a task queue, worker event contract, transactional ledger, local executor and Analyst operational command entry. This tested WebSocket channel is a separate **transport**, not evidence of an authorized integration with those components. It should remain in draft until the Analista approves the combined contract and Windows execution is verified.

## Follow-up 2026-11-05 — Link v2 (isolated environment)

- 15 unittest tests PASS under `-Werror::ResourceWarning` using Python 3.13.5 and websockets 16.0.
- `python local_smoke.py`: PASS, broker process reboot, offline replay, ACK persistence, executable fixture and heartbeat.
- `python handoff_smoke.py`: PASS with four independently running processes: broker, Analista routing **fixture**, Engenheiro SHA-256 **fixture**, Skynet CLI. Tested delegating a task and returning a correlated reply to the originator. The ACK chain was verified in SQLite.
- Hourly LINK notice is stored once per UTC hour, including when Analista is offline, and is replayed on reconnection.
- Structured audit events exclude message bodies and credentials; no production-grade audit immutability is claimed.
- Windows installer now stages and tests the package before upgrading existing stopped code, preserves old version, checks free port and refuses hot replacement; Windows script **not executed in this environment**.
- An authorized integration with the **real ChatGPT agents** Skynet, Analista and Engenheiro is **not available/validated**. No claim of real chat coordination or PC deployment.

### SHA-256 of current v2 source files

| File | SHA-256 |
|---|---|
| `link_local/server.py` | `4f6a1e4d1d64d28149aeb3294d7da73dbc0a2b758a48e15940996b3a522247a5` |
| `link_local/coordinator_sdk.py` | `85897393490dc2032ef84c4fa63d41ed180704db02e2f6a38bd353db66ebf5c5` |
| `link_local/heartbeat.py` | `ef1b85187d02ed7635f531a9080c69877b89db0531c3141b21bf6fb306ccf594` |
| `link_local/test_server.py` | `58cf6c789d5bdd514ef8c2a438e76a0cf4ab36eb6e5aefce2417a4c7acff151c` |
| `link_local/test_coordinator.py` | `a5f9ce21d221b2a0664825a70abcfc2263a5903599aa29cc9e356799ae63916e` |
| `install-windows.ps1` | `5f26cb4774f4040c286f67cb1b2a1f97c39e94b118d38745a22a0b13286c80ac` |
| `verify-windows.ps1` | `c834ce462243fbaf61a16963718150cfdb7fc2d70de874c0a0f6c54414509551` |

