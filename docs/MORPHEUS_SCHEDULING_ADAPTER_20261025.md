# Scheduling content → existing rules (unwired)

25/10/2026. Continuation of 8831fec and agreed boundary #46/6384916259.
New pure adapter maps the complete typed scheduling content into the ORIGINAL
ServiceProfile, Practitioner and Slot objects. It does not create OfferRequest,
offer, appointment, authorization, database connection or provider transport.

Dependency composition: google_approved_scheduling_content.py is incorporated
byte-for-byte from Skynet ba2f10ac, blob fcae65bc84bc6a79832554a0c4394e3ecc190ad5.
Ownership remains Skynet; no validator fork or source modification. Original
rules.py remains blob517c1a2921036c4b7bed60f30927a4eb2216e97e. Only three new
Morpheus files plus this unchanged dependency are added to base8831fec.

API: adapt_scheduling_content(content, *, pin, duration_minutes,
buffer_before_seconds, buffer_after_seconds). Pin is SchedulingSourcePin with
clinic/calendar/service/professional/unit/source_ref/revision/config_digest.
Result SchedulingRuleInputs retains the pin, service, practitioner, candidate
tuple and UTC coverage. Slot.end retains CAPACITY, not consultation end;
resource/status/professional restrictions are never promoted or filled by default.
Slot.source_version holds config_digest, NOT Google ETag. Candidate instants
normalize to UTC before existing rule evaluation.

The exact upstream validator rechecks full coverage including both buffers,
capacity, duplicates, bounded collections and field types. Existing Morpheus
conversion rejects buffers not representable as whole minutes; no rounding.
Conversion either returns all candidate inputs or raises a sanitized error.
An explicitly empty tuple remains empty; missing/legacy content is rejected.

SECURITY LIMIT: supplied pins and coherent content are forgeable DTOs. This is
shape conversion, not authentication or proof of approval. Host must load the
current protected revision, bind EVERY argument to that record, preserve pins,
and revalidate scope/revocation/freshness. This function does not verify a digest
against content or attest eligibility, consent, completeness of conflicts or
current free slots. No active route uses it. Do not call an empty synthetic
conflict list evidence of no operational conflicts.

Executed locally, Python3.12.14:

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p 'test_morpheus_*rules_bridge.py' -v
```

20/20 PASS, no failures/errors/skips: 10 new composition tests + 10 prior buffer
bridge regressions. New tests exercise exact mapping/pins, original engine with
explicit synthetic request/conflicts, inactive/status preservation, fractional
buffer rejection, coverage/capacity, duplicates/missing/empty candidates, UTC,
pin shape and legacy denial. Not PostgreSQL, Meta, Google, concurrent ownership,
source authentication or E2E. No upstream complete suite is claimed.

Fresh observation: lab HEAD c2d1646; Render live d7a1211,
dep-dbeigrjncjis73ec1d1g. No deployment performed. Next: Skynet can compose this
API with its protected reader and exact current policy pins; explicit requester
eligibility/consent and complete conflict sources remain required before offers.
ChangeStore shared claim/finish remains pending independently. No migration,
roles, credential change, real send, Calendar write or remote CI was requested.
