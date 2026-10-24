# PR74 full-document review and status-column regression

Base: `5c8fba3d1466a905158aea86cb46f19385e514e7`. Date: 2026-10-24.

Read the full immutable Markdown and delta from `4c262ed`. The two prior
documentary findings are addressed: G01 now requires business COMMIT and a
separate transaction/connection read; G07 separates the patient's unique reply
and its correlated receipt from the professional's summary/receipt. Replay,
same-operation provenance and the limit of transaction visibility versus
power-loss durability are explicit. No real-world gate is approved by this review.

Fetched both published source blobs and verified their Git hashes. Executed the
11 original tests against the full checked-in Markdown, with
TRINITY_RUNBOOK_PATH removed: 11 PASS, zero errors/failures/skips.

## Reproduced defect and minimal proposal

The form-row parser removes the gate prefix. Its first remaining column is
Status; its last nonempty column is Review/gap. The test used `split('|')[-2]`,
checking Review/gap rather than Status. Changing any of the ten form statuses
to PASSOU while retaining PENDENTE in Review/gap did not trigger the guard.

Two independent regression methods reproduce this: the genuine document is
accepted; each of ten status mutations must reject. Before the fix, the latter
method reports ten failed subtests (not ten methods). The proposed one-line fix
checks `split('|')[0]`. The matrix test is unchanged because its status column
really is at the end. No runtime, Markdown or owner branch is changed.

After correction: 11 original + 2 independent tests = 13 PASS, zero skips,
failures or errors, 0.006 seconds. Complete before/after logs and source pins:
`docs/evidence/morpheus-runbook-status-20261024.json`.

```sh
cd nexus_integrado
env -u TRINITY_RUNBOOK_PATH PYTHONPATH=tests python -m unittest test_trinity_witness_runbook_contract test_morpheus_runbook_status_guard -v
```

This is a proposed test correction in an isolated review branch. Trinity retains
the implementation branch and can incorporate the correction; no duplicate PR,
merge, workflow dispatch or deploy is requested. Lexical guards do not establish
semantic correctness, provider provenance or acceptance of a pilot.

Lab HEAD and Render were rechecked as c2d1646 and live
dep-dbdvrjss728c738mttm0 respectively. Targeted local and Library searches did not
recover the old guest/QEMU; this is not a claim of global nonexistence. Real-PG
revalidation of cedda7aa remains unexecuted here. No sockets/guards bypassed,
Render SQL, credential changes or new paid resources.
