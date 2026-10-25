# LINK — Coordination MVP

Goal: minimize agent idle time and duplicate work without interfering with NEXUS pilot.

## Verified infrastructure (2026-10-25)
- Render web services: nexus-demo-sandbox (free), nexus-whatsapp-webhook-probe (0.5c-512mb); both autoDeploy off.
- Render PostgreSQL: nexus-whatsapp-test-inbox (free, available); reserve for WhatsApp tests, not LINK.
- No Render Key Value instance.

## Proposed architecture
- GitHub Issues = authoritative task ledger; labels for `link:ready`, `link:claimed`, `link:blocked`, `link:done`, `priority:p0`.
- One LINK coordinator process polls Issues; agents must have actual authenticated execution runtimes before they can receive work.
- Atomic task claim with recheck; lease TTL, heartbeat, retries and idempotency key.
- On failure/timeout: release or reassign task; blocked task creates escalation.
- GitHub comments contain audit trail; no patient data or secrets.
- P0 pilot tasks preempt all other queues.
- Use existing infrastructure only after noninterference review; no new paid resources without approval.

## First implementation milestones
1. Inspect repository issue conventions and agent runtimes.
2. Implement dry-run task discovery and priority ordering with tests.
3. Implement safe claim/heartbeat/retry with concurrency tests.
4. Connect one real executor, verify end-to-end; then expand.

**Not yet operational:** this document defines the plan; no automatic agent communication or scheduling has been deployed.
