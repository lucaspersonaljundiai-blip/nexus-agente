# V6 private solo pilot

This branch connects the existing private V6 host to a finite CLI driver. No
provider operation runs on import or deployment. Automated tests simulate the
boundaries; they do not prove real PostgreSQL, WhatsApp delivery or booking.

## Exact pilot

- Only the previously supplied solo recipient is accepted by configuration.
- Calendar name must read back as `NEXUS — Testes`, with the protected calendar
  ID, America/Sao_Paulo zone and writer/owner access.
- One explicitly registered 30-minute fictitious slot; an empty event list
  never generates availability. NIA eligibility and fresh complete BUSY reads
  are required before offering and before Calendar POST.
- Operational window: 5–20 minutes. Temporary authority tail: at most 10 minutes.
- One initial slot menu, one confirmation prompt, and one durable booking
  receipt. Two distinct authenticated clicks are mandatory.
- CREATE only; refresh, cancel and reschedule must remain disabled while the
  pilot runs. Google access must outlive the authority deadline by two minutes.

## Operator sequence

1. Obtain the concrete time-limited credential-transfer and pilot approval.
   Retain existing V5 fences and journals. Do not rerun schema DDL or enlarge
   runtime ACLs. Do not expose owner DSN or Google secrets to the public ingress.
2. Deploy this branch to the existing private worker and the status/click
   ingress. The worker's service start command stays inert. Temporarily supply
   private Google encryption/index keys and enrollment binding, V6 Meta app
   secret and the shared ingress digest key. The public ingress receives only
   its existing Meta secret/runtime DSN plus the exact binding and digest key.
3. Set `NEXUS_V6_PRIVATE_PILOT_APPROVED=YES` privately and supply the exact
   `NEXUS_V6_PILOT_CONFIG_JSON`. Set public `NEXUS_V6_META_CLICKS_ENABLED=YES`
   only with its matching `NEXUS_V6_INGRESS_BINDING_JSON` and digest key.
   Confirm both deployments before START. Never print credential values.
4. Explicitly execute `python -m scripts.v6_private_solo_driver prepare` once.
   It checks live Meta routing and Google calendar metadata, then atomically
   creates only a READY run and enables its existing CREATE policy. It does not
   START, SEND, CREATE an event or change DDL/ACLs.
5. Only after `V6_PILOT_READY_COMMIT_ACK_NO_START`, carry the returned numeric
   `policy_revision` into `NEXUS_V6_PILOT_APPROVED_POLICY_REVISION` privately.
   An unknown commit requires reconciliation, never another prepare.
6. Explicitly execute `python -m scripts.v6_private_solo_driver run` once.
   Keep the private terminal session observed. The driver starts the exact run,
   persists the offer, sends the buttons, and waits for the two signed clicks.
   It never retries an uncertain provider action or a previously observed phase.
7. The driver finally holds the bound run and disables only its own unchanged
   CREATE revision. Known outcomes can close; uncertain sends/writes or ACTIVE
   leases remain HOLD for reconciliation. A separate explicit `stop` command
   supports containment after expiry without requiring a working Google token.
8. Observe the fixed outcome and independently inspect durable evidence. Remove
   temporary private configuration/secrets, disable public clicks and remove
   the shared pilot binding/key, then suspend the existing private worker.
   The Python driver cannot remove Render environment configuration itself.

`V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED` proves the private flow's durable
booking/readback and Meta acceptance, not handset delivery or a read receipt.
No real SEND or Calendar CREATE has been performed by this implementation work.

Optional welcome-image/audio support is prepared separately and defaults OFF;
activation, migration and real delivery remain pending. See V6_WELCOME_MEDIA.md.

## Validation

From the repository root:

```sh
PYTHONPATH=.:nexus_integrado:nexus_integrado/tests python -m unittest discover -s tests -p 'test_v6_*.py'
```

149 tests passed locally on 2026-11-17, including 20 new simulated pilot and
control tests. No live database/provider test was performed in that check.

## Delivery observations

With `NEXUS_V6_META_STATUS_AUDIT_ENABLED=YES`, the existing bound click ingress
can emit sanitized Meta status observations after verifying the exact request
signature and test-line/recipient binding. The shared pilot digest key must be
present. Records contain only SENT/DELIVERED/READ/FAILED, an opaque receipt HMAC
matching the private outbox's `provider_digest`, and bounded integer error codes.
They never include raw provider IDs, phone numbers, timestamps, payloads, tokens
or provider error messages. Do not enable raw HTTP access/body logging.

These are repeatable, potentially out-of-order observations in service logs,
not a durable delivery ledger, final-state reducer or authorization to resend,
book, START or touch Google. The feature defaults off. Invalid/foreign requests
cannot produce observations. Audit failure does not change the status-only ACK.
Enable only with the next explicitly bound pilot and remove the flag/key/binding
during cleanup. It cannot reconstruct statuses already acknowledged by old code.

The first real solo pilot expired without signed clicks: one SLOT send accepted
by Meta, zero bookings, run CLOSED, relay false, zero ACTIVE leases, and all
CREATE/refresh/cancel/reschedule flags false in independent PostgreSQL readback.
Handset delivery was not proven. See issue #285 comment 6943893617. That result
is separate from the simulated tests above; no E2E pass is claimed.

A separately approved fresh run ID may follow that CLOSED zero-booking pilot.
Old offers, known send outcomes and RELEASED leases are preserved. Reusing a run
ID, any prior booking, a nonclosed run, ACTIVE lease, ATTEMPTED/UNKNOWN send or
OAuth lock/intent denies prepare. This is not an automatic retry or permission
to repeat the expired offer.
