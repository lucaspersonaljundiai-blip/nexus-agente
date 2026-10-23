# Signed receipt ingress — independent review proposal, 23 October 2026

Base: PR #41 at `fbe9a49ff29c1f709c9ee306d1518209ff831e0e`.
Review branch: `review/morpheus-receipt-ingress-20261023`.
No new PR; this proposal is linked to the existing #41. No deployment or CI run.

## Gap addressed

The existing ledger requires a caller that has already verified signature and
route and commits before acknowledgement. The new isolated
`family_pilot_receipt_ingress.persist_signed_receipt` supplies that boundary:

1. Verify the original raw bytes with the unchanged HMAC implementation and
   configured clinic route before JSON interpretation or database access.
2. Accept exactly one status for the fixed Meta test phone, reject mixed batches,
   malformed identifiers, duplicate keys and non-finite JSON. Derive the contact
   digest exclusively from the signed recipient using the existing digest format.
3. Open a caller-supplied transactional connection, record the observation using
   the unchanged ledger, and return its sanitized snapshot only after successful
   commit acknowledgement. Reject autocommit. No schema installation or retry.

The connection factory must implement psycopg context-manager semantics: commit
on clean exit, rollback on error, close. A commit error yields a sanitized error;
even if the database committed before its acknowledgement was lost, this function
never retries. A later webhook replay remains idempotent at the ledger.

## Evidence

**44 local tests passed, zero skips:** 19 existing ledger tests, eight existing
transaction/crash tests and 17 new ingress tests. Tests use real SQLite file
transactions and synthetic HMACs; network sockets are blocked in the new suite.
Existing source/test dependencies were matched to Git blob hashes from #41.
The first collection attempt lacked the package's rules dependency; it was
copied with the exact repository hash before the successful execution.

New coverage includes valid committed correlation viewed from an independent
connection; receipt before binding and adapter restart; duplicate replay;
bad HMAC before JSON/DB; wrong route; mixed/multiple events; message-only input;
invalid recipient/provider/state; duplicate/non-finite JSON; recipient and digest
key isolation; commit failure; lost commit acknowledgement; SQL rollback;
autocommit refusal; no raw provider/contact/secret in persisted data or result;
and failed status never permitting retry or confirming delivery.

Reproduce from `nexus_integrado`:

```sh
PYTHONPATH=tests:. python -m unittest test_family_pilot_receipts \
  test_morpheus_receipt_transactions test_morpheus_receipt_ingress -q
```

No PostgreSQL test of this new boundary has run. Historical #61 receipt-ledger
PostgreSQL results do not validate this addition. Separately, the current run
rechecked #63 job120432570712: 16 guard tests plus 158 composition tests passed,
including 11 PostgreSQL and eight OIDC/PostgreSQL cases. That result is for
`375509458ae1abe1608c347ac843ee47a71cbf04`, not the later OAuth deadline proposal.

## Preserved boundaries and next step

No changes to the existing ledger, HMAC implementation, WSGI handler, outbound
sender, report, database schema, OAuth or Trinity files. Automatic PR triggers
are removed only on this review branch; workflow contents remain otherwise
unchanged and manual execution is not requested.

The new module is not imported by runtime. Its result proves logical correlation
within the supplied database only; synthetic fixtures do not establish Meta
origin or actual handset delivery. The current sender still needs reviewed
capture and durable binding of the accepted outbound provider ID. WSGI wiring,
atomicity with the existing event ledger, HTTP ACK policy, real PostgreSQL tests,
and a separately authorized provider exercise remain pending.

Next: review this proposal in #41; prepare PostgreSQL coverage and the runtime
integration plan before any activation. Keep failures/unknown sends non-retriable.
Lab HEAD remains `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`; Render live deploy
`dep-dbdka3on74is7393g2ag` was rechecked and does not contain this change.
