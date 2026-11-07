# NIA PR #225 — gates for paid transport (not authorized)

Current status: synthetic-only adapter; no paid network transport. A green CI
run validates isolated tests, **not** production readiness or OpenAI billing.

## Blocking issues
1. Official GPT-4.1 mini standard text rates were checked on 2026-11-07:
   USD 0.40 input / 1M tokens and USD 1.60 output / 1M tokens.
   Source: https://developers.openai.com/api/docs/models/gpt-4.1-mini
   A versioned policy factory now exists, but no paid transport uses it yet.
   Recheck current pricing and bind the policy to the exact request shape,
   including token ceilings and retry/other charges, before enabling it.
2. Budget ceilings reserve worst-case micro-USD and never refund capacity.
   Verify billing against official provider usage/cost evidence; an operator
   supplied evidence_ref is not verification.
3. Require authoritative PostgreSQL for all instances, safe provisioning,
   least-privilege DB permissions, audited migrations and backup/recovery.
4. Dispatch claim is at-most-once and may strand an operation on a crash.
   Reconcile uncertain commits manually. Never retry a paid request without
   independent proof that no provider request was accepted.
5. The draft gate uses an in-memory duplicate guard in addition to a durable
   PostgreSQL claim. Verify request identity and input consistency across
   retries; do not reuse an operation_id for a different payload.
6. Before a live pilot: independent security review, billing reconciliation,
   rate validation, explicit budget authorization, secret isolation, synthetic
   traffic only, rollback plan, and hard disable/kill switch.

Do not enable the OpenAI network path, send patient data, or deploy this PR
until all gates are met. No operational Google Calendar/WhatsApp test is
claimed by this branch.
