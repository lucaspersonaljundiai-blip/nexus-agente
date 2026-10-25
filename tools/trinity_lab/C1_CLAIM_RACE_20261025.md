# Trinity — C1: counterexample for naive GitHub-comment claims

**Scope and limitation:** a tiny deterministic state-machine model, **not** a test
against GitHub, Render, PostgreSQL, ChatGPT agents, NEXUS production code or any
real delivery. It makes no claim that all GitHub-based coordination is impossible.
No credentials, network operations, app imports, costs or patient data.

The coordination issue #134 discussed using durable GitHub issue/repository
records as a candidate ledger. The existing draft bridge PR #135 already has an
external delivery reconciliation mechanism and a local SQLite Store. **Do not
replace or reinterpret that code using this model.** This model only evaluates
the distinct, unsafe design: `GET issue claims; if absent POST a claim; execute`.

## Reproducible interleaving

1. Contender A GETs the claim list and sees empty.
2. Contender B GETs the same list and sees empty.
3. A POSTs a claim without a compare-and-swap precondition.
4. B POSTs a claim without a compare-and-swap precondition.
5. A and B each execute because their own claim was accepted.

Result in the model: **two claims, two effects** for a single intended operation.
Append-only durability alone is not an atomic claim. Re-reading an uncertain
publication also cannot establish that an effect did *not* happen when the ACK
was lost. The reference `atomic_claim` is only a single-process compare-and-set
countermodel, not evidence about any SQL database.

## Run

```sh
python -B -m unittest discover -s tools/trinity_lab -p 'test_c1_claim_interleavings.py' -v
```

Expected: five tests PASS. Twenty legal two-contender schedules are explored;
at least one demonstrates double execution. The fixture uses synthetic actor
labels: **they are not authenticated independent Analista/Skynet executors**.

## Engineering decision supported

GitHub comments may be a transport/audit trail, but **do not use a simple
GET-then-POST comment as the unique durable claim**. For a real C1 gate,
require an authorized, durably atomic uniqueness/claim mechanism or an equally
reviewed protocol with a demonstrated safety argument, plus separate verified
host identities and readback after restart. PostgreSQL in a separate logical DB
on the same physical instance is a *conditional candidate* requiring explicit
owner approval, privilege/isolation checks, retention review and an operator.
The existing clinical database must not be modified based on this test.

**GO/NO-GO:** this test can show a counterexample for one naive design. It cannot
prove C1 E2E, real executor identity, GitHub transport behavior, persistent ACK,
PostgreSQL transaction isolation, or exactly-once delivery. C1 remains NO-GO.

Cross-references: coordination #128/#134; Engenheiro note #134/6403988923;
Trinity contingency #46/6403649443; PR #135 and PR #149 (clinical code parked).
