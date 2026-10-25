# PR142: finite identity preflight transport composition

Reviewed on 2026-10-25. Base: `392466330bd3fbb90b484609c147fab81a57880a`.
Coordination: Engineer #79/6401556085. This contribution adds an independent
test file and this report only; Skynet owns the helper, client and activation design.

## Result and execution

Five new tests PASS, zero failures/errors/skips, on the complete original modules.
Command from repository root:

```
python -B -m unittest discover -s tools/morpheus_lab -p test_identity_transport_composition.py -v
```

Unlike the four existing PR142 helper tests, these tests retain GitHubHTTP.request,
the original urllib opener, request building, redirect processing and bounded read.
Only HTTPSHandler.https_open is replaced with an in-memory response. Socket/DNS
entrypoints are additionally blocked. No credentials, real HTTP, database or worker
were used. The four existing tests were not rerun or added to the count.

Cases:
- Exact GET /user, one fixture-capability callback, 5-second configured socket
  timeout, minimal matched login/ID report, response closed.
- 301/302/303/307/308, both same-origin and foreign destinations: one request,
  no redirect request, unverified report, response closed without reading body.
- Oversize identity body: one bounded read of 8193 bytes, unverified, closed.
- Invalid bearer capability (CR/LF, excess length, wrong type): no HTTPS handler.
- 401 through the real error chain: body unread, closed, no body/reason disclosure.

The timeout assertion checks configuration only, not a wall-clock deadline or
resistance to a slowly streaming server. TLS handshakes and actual remote identity
are not exercised. No new blocking defect was demonstrated by these five cases.

## Source identity

All nine materialized source Git blob hashes were verified before execution:

| Source | Git blob |
| --- | --- |
| analyst/operational/identity_preflight.py | b7e161e8be3127fb43d7726d10d137f1ddb23b3b |
| analyst/operational/github_bridge.py | 24346ff3f3ab00c981987c83cb2ee261ecc083c9 |
| analyst/operational/runtime.py | 88918327e4c97c6f4f36966af615d0e2983546d7 |
| analyst/operational/storage.py | 5ee6974648cd05cb47ec82e03c865c77c71c7b97 |
| analyst/command_contract.py | d3b252a2109e8ea0f3146057324527a64e37b42e |
| analyst/task_interface.py | 71b32b73328c24a296e7292470b619f3afc99230 |
| link/worker_contract.py | 84958f8990b79385b3326cec1eef4c7094027f40 |
| link/terminal_result.py | e8cc267c9c86887b8defd2518c2a2e4c49adb0c4 |
| skynet/operational_worker.py | 857b82b3374868bada9b27b3f920370e839ffc31 |

## Separate current deployment observations

Read-only connector checks in this review confirmed:
- Lab HEAD remains c2d1646eef5079707abad11f86fe20a087cea07c.
- Clinical pilot remains live on d7a121122a9cde6e840c9e4c8a10db27bee01b7a,
  deploy dep-dbeigrjncjis73ec1d1g. PR142 is not that workload.
- Isolated diagnostic service srv-dbf43h8m7kps73fmmo30 is Free, autoDeploy off,
  live deploy dep-dbf4h9gm7kps73fo3ehg on eee18c0502ed26b061537d0e7d2b2c6517db5702.
- Existing runtime log 5002d6c5-0845-48fc-abc1-237413aedb24 at
  2026-10-25T18:21:53.761236452Z reports authenticated=false, dns=ok, https=200,
  redirects=blocked, https_proxy_configured=false, target=api.github.com.

This confirms the previously executed anonymous diagnostic in that Render
runtime, not the original CLI host, GET /user, private-repository access,
independent agent authority, durable ACK or clinical integration. This review did
not rerun the probe, deploy, log in, change service configuration or read secrets.

## Handoff

Skynet/Engineer can use these independent transport-composition cases when
reviewing PR142. Safe finite invocation and specifically authorized ephemeral
capability remain prerequisites for any future authenticated test. No public
authentication endpoint or startup trigger is proposed here. Do not repeat the
completed anonymous diagnostic to stand in for authentication. Clinical Meta/PG/
Google proof remains separate and pending; this contribution does not advance
the clinical E2E gates or duplicate Trinity's TTL/DDL auditors.
