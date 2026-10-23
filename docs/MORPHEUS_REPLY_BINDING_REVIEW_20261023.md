# Accepted reply binding — review proposal, 23 October 2026

Incremental base: `647758d03c54b1b824e8bc6d5c65baf88212c9ee`, on the existing
`review/morpheus-receipt-ingress-20261023` branch linked to PR #41. No new PR,
deployment, CI dispatch, real message or credential change.

## Gap and candidate

The current sender validates a provider message ID but discards it when recording
`accepted`. The proposed `family_pilot_reply_binding.persist_accepted_reply`
validates a single response from a trusted transport, derives the existing
contact digest and atomically records both `accepted` and the ledger's hashed
provider reference. It returns only after commit acknowledgement. Queued/none
events cannot be promoted; conflicting references roll back both writes.

This is a persistence adapter, not an authenticated transport. The caller must
provide the actual response from its trusted no-redirect Meta request, never
client-submitted JSON. It does not send, authorize a send, retry, install schemas,
read credentials or prove that supplied data came from Meta.

The pilot contract deliberately requires HTTP 200, WhatsApp product, one message
ID, matching contacts input/wa_id and no error or held status. It accepts only the
fixed test phone and digit-only registered recipient; it does not normalize IDs
or claim compatibility with every WhatsApp identity/message type. Unexpected
responses fail closed and must be reconciled, never resent automatically.

Reference inspected: [Meta's Cloud API collection](https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api?entity=folder-08213e00-c6d0-48a2-8be8-62247b8d29bd)
shows a 200 response with product, contacts and message ID. The current direct
Meta Message API page returned HTTP 429 during retrieval. This adapter's stricter
pilot contract must still be checked against the authorized real response.

## Executed evidence

**69 local tests PASS, zero skips**, Python 3.12: 19 existing ledger + eight
transaction/crash + 17 ingress + 21 new binding/composition + four new PG guards.
Existing dependencies were checked against the exact GitHub blob hashes.
SQLite file transactions and synthetic responses/HMACs are used, with network
sockets blocked in the boundary fixtures. No PostgreSQL engine ran here.

New cases cover accepted-without-delivery; both response/receipt orders across
connection restart; duplicate and conflicting provider references; invalid HTTP,
recipient, product, body and JSON ambiguity before DB access; queued/none/foreign
events; state-update-plus-reference rollback on SQL/commit failure; actual fixture
commit with lost acknowledgement; no automatic retry; no raw recipient/provider
IDs in persisted results; and unrelated receipt IDs never confirming delivery.

```sh
cd nexus_integrado
PYTHONPATH=tests:. python -m unittest test_family_pilot_receipts \
  test_morpheus_receipt_transactions test_morpheus_receipt_ingress \
  test_morpheus_reply_binding test_morpheus_receipt_boundary_pg_guard -q
```

## PostgreSQL preparation, not execution

`scripts/morpheus_receipt_boundary_pg_review.py` prepares **seven real PG cases**:
two arrival orders, insert failure rolling back accepted state, lost commit ACK,
four concurrent identical bindings, conflicting provider IDs and binding racing
a signed receipt. It reuses the existing immutable runner's non-root, marked
loopback PostgreSQL 16 target/durability guards; no DSN input or cluster startup.
Completion requires seven executed cases, zero skips and zero failures/errors.
Offline tests only collected the cases and verified refusal/result guards.

After provisioning the already documented disposable local lab and obtaining any
required execution/cost authorization, the intended command is:

```sh
PYTHONPATH=. python -m scripts.morpheus_receipt_boundary_pg_review \
  --lab-root /path/to/morpheus-receipt-pg-lab \
  --opt-in morpheus-receipt-local-synthetic-v1
```

Historical receipt PG evidence and #63 OIDC PG evidence do not cover these new
adapters. The new seven cases remain unexecuted; no CI authorization is assumed.

## Next integration step

Review both adapters and run their PostgreSQL composition. The actual sender and
WSGI still do not import them. Subsequent reviewed wiring must capture the trusted
response before it is discarded, make the transaction/HTTP ACK boundary explicit,
and handle crashes before capture as uncorrelated unknown sends without retry.
No HMAC, ledger, sender, WSGI, OAuth, Trinity or workflow file changed in this
increment. Skynet independently reviewed OAuth deadline proposal `7f26034` in
PR #63 comment6366170006; that review does not deploy or include it in prior CI.

Fresh lab HEAD: `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`; Render live deployment:
`dep-dbdka3on74is7393g2ag`. The full real Meta/PostgreSQL/reply/delivery and
server-OAuth/Calendar-test lifecycle remain unproven.
