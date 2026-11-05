# LINK — NEXUS pilot local message transport

**Status:** Transport tested in an isolated environment; no proof yet of operation on the owner's Windows PC or integration with the real ChatGPT agents. This package is not a production patient-data service.

## Install on Windows

1. Install trusted Python 3.11+ with `py.exe` launcher. Extract the ZIP locally.
2. Open PowerShell **as the current user** in this folder and run `./install-windows.ps1`. It installs under `%LOCALAPPDATA%\NEXUS\Link` and should not require administrator rights. It runs local tests **before** starting the service, and refuses to overwrite a running LINK task or an occupied port.
3. The installer creates unique agent tokens in `%LOCALAPPDATA%\NEXUS\Link\agent_keys.json`, restricts file permissions, registers `NEXUS LINK Server` at user logon and `NEXUS LINK Health` hourly. It starts the server and checks a real WebSocket ping.
4. Confirm scheduled tasks (`Get-ScheduledTask -TaskName 'NEXUS LINK*'`), then restart Windows and run `python -m link_local.heartbeat` from its installation folder to validate recovery. The tasks run when that user is logged on; PC must be on and logged in.

**Be aware:** This is an installer you must actually run on Windows (or use Work's computer execution). Merely reading this document or opening the PR does not install a server.

## Security and known limitations

- Binds only `127.0.0.1:8765`; no router port forwarding or public internet access.
- Unique tokens prove possession of a local credential, **not** identity of separate ChatGPT conversations. Other processes in the same Windows user session that can read the local key file can impersonate agents. For independent executors use isolated OS users/secrets and a supported adapter.
- SQLite stores message bodies **unencrypted**. Use non-sensitive synthetic test content only until encryption and retention controls are reviewed; no patient data.
- `Analista` is the only agent authorized to send directly to any other agent. All other senders must route tasks through `Analista`.
- `stored` means durable SQLite storage, `ack_saved` means receipt recorded, `delivered` means ack observed by sender. **ACK alone is not proof the requested task was executed.** Actual executors need explicit adapter callbacks that process tasks and only then ACK/reply.
- `LINK` heartbeats verify only that the broker responded, not that any external agent is online.
- Clients are independent processes; there is no platform-supported integration included for ChatGPT chat sessions. Do not claim live Skynet/Analista collaboration from CLI-only messages.
- Do not merge or deploy NEXUS production until reviewed. No paid Render services are created by this package.

## Manual client smoke test

With the broker running, use two separate PowerShell terminals and **individually** set the `LINK_AGENT_TOKEN` value (do not print token in logs):

```powershell
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$keys = Get-Content (Join-Path $root 'agent_keys.json') -Raw | ConvertFrom-Json
$env:LINK_AGENT_TOKEN = $keys.Analista
& (Join-Path $root '.venv\Scripts\python.exe') -m link_local.client --agent Analista listen --ack-after-print
```

In the other terminal configure `$env:LINK_AGENT_TOKEN = $keys.Skynet` and run:

```powershell
& (Join-Path $root '.venv\Scripts\python.exe') -m link_local.client --agent Skynet send --to Analista --kind task --body 'Teste de transporte sem dados pessoais'
```

The Analista terminal should show an event. This tests transport identity keys, not an autonomous agent.

## CLI commands

- `python -m link_local.client --agent LINK ping` (env `LINK_AGENT_TOKEN` required).
- `python -m link_local.client --agent Skynet send --to Analista --kind task --body '...'`.
- `python -m link_local.client --agent Analista listen` (prints but does not ACK task processing).
- `python -m link_local.client --agent Skynet status --id <message-id>`.
- `python -m link_local.backup` creates a consistent local SQLite backup (without agent tokens).

## Rollback

```powershell
Stop-ScheduledTask -TaskName 'NEXUS LINK Server' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'NEXUS LINK Server' -Confirm:$false
Unregister-ScheduledTask -TaskName 'NEXUS LINK Health' -Confirm:$false
```

Keep `%LOCALAPPDATA%\NEXUS\Link` for message recovery unless you deliberately decide to remove it. Do not destroy messages/secrets as part of an automated rollback.

## Acceptance gates

- [x] Actual TCP/WebSocket test connections (isolated development container)
- [x] Persistent offline delivery, ACK, duplicate protection, coordinator-only routing (isolated development container)
- [ ] Identical tests execute on Windows
- [ ] Post-logon auto-start and hourly checks verified in Windows Task Scheduler
- [ ] Two **actual authorized executors** Skynet and Analista perform task and independent response
- [ ] Independent Engenheiro executor integrated
- [ ] Security review and patient-data protections before operational deployment

Follow up in GitHub issue #223, draft PR #224.

## Pluggable executor SDK (no simulated chat identity)

`link_local.executor_sdk.run_executor(agent, token, handler, port, checkpoint)` accepts an **actual authorized application callback**, processes a broker message, checkpoints its result, sends a correlated reply and stores the ACK. The broker never executes remote commands from messages. Install a handler only in a separately authorized executor process; the SDK does not connect ChatGPT chat sessions by itself.

A tested callback example (not a ChatGPT agent):

```python
import asyncio
from link_local.executor_sdk import run_executor

async def handle(message):
    # Replace with an approved executor integration. No shell/eval here.
    return 'Processed task ' + message['id']

asyncio.run(run_executor('Engenheiro', token_from_separate_secure_config, handle))
```

For Windows recovery verification after reboot, run `verify-windows.ps1` from the ZIP, or from the repository root if using the matching GitHub version. The verifier does not change configuration. Transport/protocol validation covers callback execution in a test environment, but does not claim real ChatGPT agent participation.

## Independent-process executable smoke test

`python local_smoke.py` launches the broker, sender/receiver clients and an isolated **test-only fixture process** that computes SHA-256 from a task body and returns a correlated reply. This validates an actual process callback without granting arbitrary code execution. The fixture is not Skynet, Analista or Engenheiro as a ChatGPT agent, even though it uses a test credential name.

## Existing NEXUS communication components

The prior draft branches already contain `link.worker_contract`, transactional task ledger and an `analyst/operational` CLI (PRs #108/#111/#119/#132). This WebSocket broker is an isolated **transport**, not a replacement for their claim/lease or results policy. Before connecting real NEXUS executors, the Analista and Skynet must integrate the broker with the authorized existing ledger or confirm a migration, without running competing coordinators.
