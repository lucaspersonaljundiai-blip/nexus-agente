# Local HTTP and focal scheduling evidence — 5 November 2026 (Brazil)

Source tested: `40171228630e9b0fdb2cf568b542d3c6cdf2d904` (PR #222).
This is a real HTTP smoke on the user's Windows/Ubuntu WSL2 PC. It adds no
runtime change and does not establish operational readiness or M0.

The private file passed the official preflight. Its service flags were all off.
The test used the existing launcher's `build_command()` and
`child_environment()` directly with a bounded child process, the project venv,
one Gunicorn worker and two threads. Binding was exclusively `127.0.0.1:8765`;
the listener's socket belonged to that test process group. No forwarded
headers, cookies, credentials, request bodies or query strings were supplied.

| Request | Observed status | Exact JSON checked |
| --- | --- | --- |
| GET /healthz | 200 | alive=true, production_ready=false |
| POST /healthz | 405 | error=method_not_allowed |
| GET /operator/pilot/supervisor | 503 | error=supervisor_unavailable |
| GET /oauth/google/status | 503 | error=supervisor_unavailable |
| GET /operator/login | 503 | error=supervisor_unavailable |
| GET /webhooks/whatsapp | 503 | error=supervisor_unavailable |

All six contracts passed. The test terminated only its own process group;
master exit code was zero, no group members remained, and the loopback port
was closed. A before/after digest proved that private configuration bytes did
not change. An independent agent in the same session inspected the helper
and result; it did not rerun the test. This is not external certification.

The local helper was not promoted into another maintained runner. Its SHA256
at execution was `79ab7f189198c11a0f59df247eb22f6abd028033992406d85ba58dcfb24b97d1`.
It was run with the project interpreter's `-B` option, without `-O`. Its bounded
cleanup succeeded in this run; this result is not a claim that every possible
process-termination race has been tested.

## Reproduction using the existing launcher

Use an isolated checkout of the source SHA and the documented project venv.
Preserve existing changes. Read `docs/local-pilot.md` and inspect the launcher
before execution. Keep all service flags disabled in the owner-only private
file. Abort if port 8765 already belongs to another process; do not stop it.

From the checkout root, run the official preflight, then launch in a dedicated foreground terminal:

```sh
/home/lucas/nexus-agente/.venv/bin/python -B scripts/run_local_pilot.py --config /home/lucas/.config/nexus/pilot.json --check
/home/lucas/nexus-agente/.venv/bin/python -B scripts/run_local_pilot.py --config /home/lucas/.config/nexus/pilot.json --run
```

From a second WSL terminal, issue only the following requests and compare both
status and JSON with the table. These paths contain no credentials or tokens.

```sh
curl --noproxy '*' --max-time 5 -sS -i http://127.0.0.1:8765/healthz
curl --noproxy '*' --max-time 5 -sS -i -X POST http://127.0.0.1:8765/healthz
curl --noproxy '*' --max-time 5 -sS -i http://127.0.0.1:8765/operator/pilot/supervisor
curl --noproxy '*' --max-time 5 -sS -i http://127.0.0.1:8765/oauth/google/status
curl --noproxy '*' --max-time 5 -sS -i http://127.0.0.1:8765/operator/login
curl --noproxy '*' --max-time 5 -sS -i http://127.0.0.1:8765/webhooks/whatsapp
```

Stop the foreground test with Ctrl-C and verify that its master/worker exited
and port 8765 is closed. Do not use broad process-name termination. This manual
procedure reproduces the HTTP contracts; it is not the exact bounded helper
invocation used for the recorded JSON.

## Focal scheduling checks with simulated dependencies

The [external-calendar QA request](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/79#issuecomment-6672441117)
was exercised with the existing `test_family_supervised_renewal` fixture and two
new tests in `nexus_integrado/tests/test_family_external_calendar_race.py`.
The reader, provider, worker and journal code are real; SQL is translated onto
temporary SQLite, and Google transport and external occupancy are simulated.

- A conflict appearing before the decisive READ is observed: confirmation is
  refused, no journal is created, no Calendar POST occurs and no patient
  confirmation is queued.
- A different external event appearing after READ is not observed by the GET
  of the NEXUS event ID. The trace is READ → external conflict → GET → POST.
  After a simulated 201, the journal becomes applied and confirmation is queued.
  No confirmation precedes the POST. This passing test **documents an unresolved
  external race**, not atomic prevention of overlapping external appointments.

Both new tests passed in their final repository location (2/2, 0.070 seconds).
Their author previously ran the same two cases in 0.102 seconds; that run
overlaps and is not added to the count. Both temporary SQLite files were removed.
Guards observed zero attempts through the patched network/DB connection entry
points. No Meta send occurred. This is not PostgreSQL or live Google evidence.

```sh
cd nexus_integrado
/home/lucas/nexus-agente/.venv/bin/python -B -m unittest discover -s tests -p test_family_external_calendar_race.py -v
```

The [TTL observation](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/187#issuecomment-6652553917)
was also audited by another agent in this session. The real confirmation path
uses `CLOCK_TIMESTAMP()` during offer inspection, in the INSERT predicate and
again after INSERT/window-lock waiting. Expiration at the last check rolls back
the reservation and provenance savepoint before confirming.

Twelve existing offline tests passed in 0.154 seconds: eight post-insert deadline
tests, three offer tests and one provenance test. They advance a simulated clock
around INSERT/lock waits and run the real `_patient_turn`; fixture TTL is 120
seconds. This is **not** a real PostgreSQL transaction held longer than 300
seconds, nor a deadline guarantee through COMMIT or external HTTP. No new defect
was reproduced and no runtime change was made.

From `nexus_integrado`, reproduce those twelve cases with the project venv:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests /home/lucas/nexus-agente/.venv/bin/python -B -m unittest -v \
  test_family_pilot_post_insert_deadline \
  test_family_pilot_offer_snapshot.OfferTests.test_production_path_retains_consent_role_window_and_expiry_predicates \
  test_family_pilot_offer_snapshot.OfferTests.test_expired_at_confirmation_does_not_insert \
  test_family_pilot_offer_snapshot.OfferTests.test_expiry_during_insert_fails_closed_sql_contract_double \
  test_family_confirmation_provenance.ProvenanceTests.test_expiry_during_insert_rolls_back_proof_and_reservation
```

These 14 distinct offline tests and six HTTP contracts are separate sets. The
earlier PostgreSQL and 181 runtime test results have not been rerun or relabeled
as part of this increment.

## HTTPS decision and remaining dependencies

GitHub research found the historical origin
`https://nexus-whatsapp-webhook-probe.onrender.com`, not a route to this PC.
The Render web service and database remain suspended by the user. References:
[old callbacks](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6372369848),
[local direction](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/187#issuecomment-6649515124),
[latest local-state review](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/166#issuecomment-6672628524).

A portable official cloudflared 2026.10.7 binary was downloaded and its release
SHA256 matched. Only version/help commands ran. No service was installed,
global PATH changed, public URL allocated or tunnel started. The binary is a
local preparation artifact, not committed to the repository.

When offered a temporary HTTPS route restricted by email, the user explicitly
selected **keep local access only**. Do not treat continued local work as
permission to create a tunnel, reactivate Render or change Google callbacks.

The existing Google client callbacks still target suspended Render. The local
Google/supervisor preparation still lacks the HTTPS origin, client secret,
verified operator/clinic/calendar/Google-sub bindings, and an approved service
identifier. First-use identification is excluded by the supervisor composition;
publishing a URL alone cannot grant it. WRITE consent is a separate gate with
its own mapping and policy. Real Meta configuration and participants are also
not established. No credentials or identities were fabricated to pass a gate.

The same canonical HTTPS origin is required by Host, Secure cookies and CSRF.
No HTTP downgrade, copied Render Host, alternate callback or consent bypass was
used. This local-only decision leaves external OAuth/Meta integration pending.

## Limits

HTTP transport is proven; public HTTPS, provider delivery and Google consent
are not. The 503 responses are expected disabled-state behavior, not a new
OAuth failure. No application START was requested. The disabled gate prevents
composition, database access and provider calls by code inspection; this helper
did not independently trace network or database connections. Existing disposable
PostgreSQL journeys remain separate evidence, with Google/Meta simulated.
Final catalog read after this preparation found zero `nexus_rehearsal_%` databases.
