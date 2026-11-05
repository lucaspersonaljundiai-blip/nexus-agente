# LINK — NEXUS pilot local message transport

**Status:** Transport tested in an isolated environment; no proof yet of operation on the owner's Windows PC or integration with the real ChatGPT agents. This package is not a production patient-data service.

## Install on Windows

1. Install trusted Python 3.11+ with `py.exe` launcher. Extract the ZIP locally.
2. Open PowerShell **as the current user** in the extracted package and run `./install-windows.ps1`. From a GitHub checkout, run `./install-link-windows.ps1` in the repository root. It installs under `%LOCALAPPDATA%\NEXUS\Link` and should not require administrator rights. It runs local tests **before** starting the service.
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

## New: genuine routing adapter contract (not a ChatGPT chat connector)

`link_local.coordinator_sdk.run_coordinator(token, decision, checkpoint=...)`
provides the **Analista** coordination transport adapter. A separately authorized
Analista executor supplies a decision function: for an incoming task, return
`("Engenheiro", "bounded task text")` to delegate, or return a short string
to answer directly. The adapter stores the decision before forwarding; a reply
from the worker must match the delegated message ID and worker identity before
it is sent back to the original requester. Forwarded replies preserve the
original correlation ID. The decision callback must be pure/idempotent and must
not execute shell commands or access unapproved personal data.

`link_local.coordinator_fixture` and `link_local.worker_fixture` are deliberately
**test fixtures**. Running them does **not** connect or impersonate the actual
Skynet, Analista or Engenheiro conversations in ChatGPT. Real integration
requires a supported API, authenticated independent executor runtime, and a
separately reviewed bridge. A broker token only authenticates a local process;
it cannot identify a ChatGPT session.

## Hourly LINK work: what actually happens

The Windows `NEXUS LINK Health` scheduled task runs
`python -m link_local.heartbeat` at one-hour intervals. It authenticates,
checks the live broker, appends a local heartbeat, and queues a durable `notice`
addressed to Analista. The notice ID is stable within each UTC hour to avoid
repeated notifications on retries. The notice contains no message bodies,
secrets or patient details. **It does not autonomously browse, reason, use
ChatGPT credits, or assign tasks**. Those actions require an authorized
independent executor.

A structured `audit_events` SQLite table records presence, message storage and
recipient ACK metadata without copying message bodies or credentials. This is
a pilot audit, **not** cryptographically immutable, encrypted, or compliant
by itself with production patient-record requirements.

## Additional validation

From the **installed directory** on Windows:

```powershell
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
Push-Location $root
try {
    $python = Join-Path $root '.venv\Scripts\python.exe'
    & $python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -v
    & $python local_smoke.py
    & $python handoff_smoke.py
} finally { Pop-Location }
```

The installer runs these three checks against a staged package before copying
it into `%LOCALAPPDATA%\NEXUS\Link`. If an existing LINK task is running, it
refuses to replace its live code. If a stopped version is upgraded, it retains
a backup directory. Verify on the owner's Windows with `verify-windows.ps1` from the ZIP, or `verify-link-windows.ps1` from the GitHub root.
The post-boot check requires the scheduled server task to have started since
the last Windows boot; it does not claim the real chat agents are running.

The Linux container test suite and the process-level handoff were run on
2026-11-05. PowerShell and Windows Task Scheduler remain **unverified** here.

## Post-reboot evidence

The installer writes `installed_at_utc.txt` only after the broker passes the live
heartbeat, and schedules the monitoring task with a single-instance policy.
`verify-windows.ps1` compares that timestamp to the last Windows boot and the
scheduled server's last run. Before a genuine post-install reboot, the report
correctly says **PENDING** rather than claiming startup recovery was proven.
