> Cleanup correction: the signed rehearsal in this historical run had an unsafe clinic-wide cleanup. Do not rerun commit c1fa426 against persistent data. See [the correction and fresh disposable-database evidence](local-rehearsal-isolation-20261105.md). No actual data loss is established.

# Local autonomous execution — 2026-11-05

Base: 480b80e. All 17 remaining failed cases resolved. The full suite now runs 3582 tests with zero failures/errors (two additional deadline/SCRAM tests). Python 3.14.4 stayed in place. Node was already installed on Windows; the local venv wrapper reuses it for the JavaScript test, with no package installation.

The fixes keep runtime tenant/privilege enforcement intact: sender fixtures use nexus-piloto and model PostgreSQL privilege catalog reads; receipt SQLite fixture understands the current finite window DDL; no-runtime-DDL fixture supplies the required clinic argument; post-INSERT deadline fixture now applies its delay/missing-window fault after INSERT, while an added test verifies a missing window before INSERT never claims. Local preflight now requires explicit require_auth=scram-sha-256, as requested in PR221 review.

## Reproduction

From repository root in WSL, with Node on PATH:

    PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=nexus_integrado:nexus_integrado/tests .venv/bin/python -m unittest discover -s nexus_integrado/tests -q

The 17 old failures are identified in local-supervisor-fixtures-20261105.md. The old and new counts must not be added. The focused run contained 83 tests before adding the two regressions; the final full suite is the authoritative count.

## Real PostgreSQL acceptance

scripts/local_db/validate_authenticated.py uses the private existing DSN. Every runtime connection proves session_user=current_user=nexus_pilot_runtime_v1 and TLS. Eight checks passed: real identity/TLS, foreign reads hidden, own INSERT/retry, foreign INSERT denied, own UPDATE/foreign UPDATE blocked, savepoint failure preserving earlier work, outer rollback removing writes, concurrent authenticated transactions yielding one booking. Owner maintenance is used only for synthetic foreign seeding/cleanup; no SET ROLE is used for runtime evidence. Concurrent winning row and foreign fixture are removed. No migrations are replayed by this test.

scripts/local_db/validate_signed_local.py exercises the real signed WSGI boundary, SCRAM connection, PostgreSQL, patient questionnaire, 300-second offer, selection without booking, separate confirmation, persisted single booking, Meta-send claim and receipt ledger. Only outbound Meta HTTP is replaced. A second real connection verifies event durability inside start_response, before ACK. Invalid signature writes nothing; replay produces neither another booking nor another send; an uncertain provider outcome is retained and not retried. A correlated signed delivered receipt for the patient is proved. All synthetic rows are cleaned.

**This journey uses the pre-existing fictional scheduling lane. It does not consult or create a Google Calendar event. It is not the complete requested integrated acceptance.** Attempting the doctor's AGENDA response proves the current family sender excludes MEDICO. The text can be generated/stored, but no doctor send/receipt is produced. This policy was not broadened.

## Supervisor preparation

The 25 scheduling tables were preserved. Missing operator session/OAuth/read-policy/scope/approved-config schemas were composed from eight exact official sources, reviewed for absence of SECURITY DEFINER, rehearsed in a rollback transaction and installed in a separate transaction. Artifacts: authority_structure.sql, authority_structure_sources.json, authority_rehearse.sql, authority_install.sql. Both targets are fixed to nexus_pilot_local/postgres; pre-existing authority schemas cause rejection. Eighteen empty authority tables were added, producing 43 tables total, all ENABLE/FORCE RLS. New schemas/tables have no PUBLIC/runtime access, no credentials, no synthetic approvals or policies. This prepares storage without issuing authority.

readiness_local.py is read-only and prints only names/status. All required relations now exist. The current real supervisor/OAuth remain disabled. Runtime has no access to WRITE policy, and seven configuration names are missing: client ID/secret, HTTPS origin, bindings, encryption/index keys and service ID. Existing database password was preserved. No START or external provider request occurred.

## Activation work still requiring decisions/authorization

See LOCAL_ACTIVATION_PREPARATION.md. OAuth account/client/calendar binding, independently consented READ/WRITE grants and protected local policy provisioning are required. Professional notification needs an authorized recipient and separate delivery policy/path; current patient-only sender deliberately excludes the doctor. HTTPS publication and callback changes, real START and a real message/event test need explicit authorization. No Render changes or new costs occurred.

Windows read-only check: all three firewall profiles enabled, Defender antivirus and real-time protection active, PostgreSQL and NEXUS listeners confined to 127.0.0.1 in Windows and WSL. These observations are not a public-exposure approval or complete Windows security certification.
