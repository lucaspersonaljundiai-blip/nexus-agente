# After CLOSED: minimal legitimate continuity contract — not implemented

CLOSED is an administrative disposition, NOT scheduling readiness. This component
never creates the next run, restores CREATE, issues START or calls Google.

## Indispensable transition conditions
1. Exact old CLOSED fence + exactly one acknowledged closure audit + original
   immutable claim/history/owner/generation and external archive match. Unknown
   historical provider outcome remains INDETERMINATE_NOT_REPLAYED. Never relabel
   it successful or reset/reuse any old claim/nonce.
2. One separately explicit authorization binds the complete NEXT context (target,
   new unique run/custodian/claim, approved source config/policies, credentials,
   budget and chosen operational horizon). Validate current credential/consent/
   scope/config coverage for that horizon; do not renew again merely because the
   previous run ended. Remaining valid credentials may be reused WITHOUT exchange.
3. A new dedicated administrative transition must CAS old CLOSED + audited
   generation to a distinct run/generation, preserve old history, and create new
   authority records. Existing successor helper is unsuitable because it demands
   RUNNING: do not temporarily fabricate RUNNING on the old run to call it.
4. Prepare new context under durable admission exclusion. Any initial RUNNING
   state would belong only to the NEW explicitly authorized context, with readiness
   absent until independent verification. CREATE restoration requires its own
   exact policy CAS + credential checks and must be atomic with, or protected by,
   admission fencing honored by ALL consumers. A process-local stopped flag alone
   is insufficient; REFRESH=OFF consumers must not bypass the intended exclusion.
5. Only after verified preparation and known commit may separately authorized
   supervisor/start and functional test proceed. Integration with Engenheiro's
   restart recovery is reviewed at that boundary; no competing auto-recovery here.

## Pilot design guards, not immutable security requirements
The exact two-hour window, start-before-T0 rule and 15-minute preparation allowance
are pilot design choices. Changing them requires a reviewed explicit operational
profile/code/config change, not a forged timestamp or silent expiry extension.
No new arbitrary time window is proposed here; choose the required test horizon
once, together with config/credential coverage and budget, rather than serial
provisional renewals. The 60-second maintenance lease is a separate bounded
transaction-safety design; no evidence here establishes it as historical cause.

## True execution blockers remaining
This closure prototype still needs validated PostgreSQL behavior and a configured
trusted connector mapping for existing authenticated Render/backend/archives.
Backend observation used while row locks are held must not call a conflicting
FOR UPDATE snapshot on a second session. If no existing lock-free observation is
available, obtain process-barrier evidence before locks and perform in-transaction
checks directly on the owner cursor; do not invent a new endpoint or bypass locks.

No bridge, authority table, schema or transition in this document has been applied
to NEXUS. A future authorization is needed before external security-state changes.
