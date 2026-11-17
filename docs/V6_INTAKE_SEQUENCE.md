# V6 conversational sequence — integration pending

Lucas rejected the run04 conversation despite its verified booking/media delivery. The current driver sends SLOT then CONFIRM then welcome media. This branch prepares a pure state transition module; it is NOT wired into the live driver and must not be described as a deployed fix.

## Recovered V5 reference

Source: work/solo-v5-ten-minute-retained-20261115, nexus_integrado/nexus_adaptacao/family_pilot_pg.py, questionnaire branches motive/visit/exams/exam_kind. The existing sequence asks motive (evaluation/cleaning/review), first visit/return, exams (yes/no/unknown), and exam kind only for yes. No patient-name question was found in that questionnaire; do not invent one as an established V5 requirement. V5 also has an optional home menu; this module only covers the recovered questionnaire. Audio preference/full recording catalog is not restored by this change.

## Prepared behavior

Welcome image → welcome audio → motive → visit → exams → optional exam kind → READY for fresh availability. Each media/question requires a persisted provider acceptance before advancing. Each answer must reference the current revision; invalid answers and old revisions do not advance. Unknown/rejected send holds the plan. STOP/human ends questionnaire progression. READY is never permission to book.

## Required before any live retest

1. Add reviewed V6 durable intake/event/outbox storage and explicit migration/least privileges; never reuse V5 tables or run DDL from ingress.
2. Verify signed inbound text/buttons against exact V6 line/sender/run and question reference. Persist event deduplication and state/outbox atomically before ACK. A pure revision parameter is not authentication. For unbound late numeric text, request the current question rather than guessing.
3. Add sequential private transport claims/leases and receipt linkage for welcome/question messages before the offer exists. Preserve existing run/consent/window/line guards and uncertainty reconciliation. Current V6MediaStore requires SELECTED+accepted CONFIRM; merely moving welcome_once will fail and must not be bypassed.
4. Gate issue_offer_once on durable questionnaire completion, consult real availability then start the offer TTL. Preserve selection and explicit confirmation, fresh prewrite check and idempotent booking receipt. Do not consume offer TTL while collecting answers.
5. Update private driver and signed ingress composition; add persistence/restart/duplicate/out-of-order integration checks. Review actual handset order before user acceptance. Do not present pure tests as E2E.

## Local verification

python -m unittest discover -s tests -p test_v6_intake_sequence.py -v

9 tests PASS: no-exams path, exams branch, unknown exams, answer before prompt, stale answer, replayed media receipt, unknown/rejected hold, invalid answer, stop/human. No provider/database interaction, deployment or new booking.
