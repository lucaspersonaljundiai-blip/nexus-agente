# Current host composition — local candidate, NOT deployment

Remote read 2026-10-23 21:52 UTC: feature/nexus-meta-webhook-http-probe-20261021 at c2d1646eef5079707abad11f86fe20a087cea07c. All 467 original blobs were materialized and Git-hash verified. The local baseline tree is exactly remote tree 5aa382a217346c60ec7a1eff288974b48e2a2b24. Local baseline commit fa42776e36cd9a84f52ca09fa149951de3bba247 is SYNTHETIC (not remote ancestry). This is not the a24/497 tree used as a substitute host.

README instructions read; no AGENTS present in remote tree. Issue46 latest reservations restrict Morpheus work to its booking journal/outbox paths, which are untouched; this is not a claim of external lock ownership. No publication, deploy, startup activation, credentials, schema writes, roles or provider calls.

## Narrow integration
Four existing implementation files change:
- google_integration_runtime.py: reviewed optional identification factory/routes plus WSGI response boundary. Existing Morpheus config loader, build_runtime, certificate/cache logic and six original routes preserved.
- meta_webhook_wsgi.py: exactly two routing/import lines add forwarding for identification; all other bytes remain original ef2dfac033774d897363e7dce5343513b8ff13b0.
- google_operator_login_http.py: reviewed WSGI transport-error boundary only.
- google_oauth_backend_http.py: reviewed WSGI boundary and Morpheus deadline revalidation after exchange/verification, already present in reviewed source4977955.

Four missing dependencies are copied exactly from reviewed 497795504ededb99b8a806c8f2c4ac0ba300681e: google_operator_identification.py, google_operator_identification_http.py, google_operator_identification_pg.py, google_operator_candidate_pg.py. No private approval adapter, alternate runtime/smoke host or public approval endpoint is added. No unrelated google_clinic_reader/google_readonly changes from that branch are imported. Global identification remains absent/disabled and returns503.

Source/blob overlay is recorded in HOST_CURRENT_COMPOSITION_MANIFEST_20261023.json. Tests copied from review include one narrowed derivative, test_google_login_transport_current_host.py: only the seven ResponseLossExperiment tests; three tests for an unused alternate runtime were omitted rather than adding that runtime just for test dependency closure. The first attempted run reported these missing alternate-test dependencies; no application regression was concealed.

## Verification and known inherited failures
693 selected offline tests PASS, zero skips/errors/failures. Includes complete actual host startup/import and all seven startup dependencies from this FULL tree, with no NEXUS_OFFLINE_HOST_DEPENDENCIES fallback. Scope/module list in HOST_CURRENT_COMPOSITION_TESTS_20261023.json. No real PG/network. Existing trusted psycopg3 package was imported from an already installed laboratory site-packages directory solely for mocked receipt tests; nothing installed or started.

Broader first pass:710 tests,2 failures/11 errors. Ten errors were missing psycopg in the main venv and disappeared with existing local package available. Three behavioral failures remain inherited from c2d1646 and were independently reproduced on the exact unmodified baseline (17 tests across these three modules:2 failures/1 error):
- test_family_pilot_pg: fake sender fixture rejected by current explicit target-role gate.
- test_meta_private_db_check: expected to_regclass as final SQL, while current diagnostic includes aggregate counts afterward.
- test_meta_test_reply_claim: expects old hashed inbound receipt key, current one-shot uses approved lab operation ID.

Those three modules are explicitly excluded from the693-pass set; their source is untouched. This is NOT a claim that the whole repository regression is green. Repair belongs to a separate coordinated scope, not this integration patch.

Reproduction from nexus_integrado with existing venv:
```
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python - <<'PY'
import json,sys,unittest
sys.path.append('/workspace/scratch/bc65923f56f2/pg-local-lab/venv/lib/python3.12/site-packages')
m=json.load(open('../docs/HOST_CURRENT_COMPOSITION_TESTS_20261023.json'))['modules']
r=unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromNames(m))
assert r.testsRun==693 and r.wasSuccessful() and not r.skipped
PY
```

Operational blockers unchanged: administrator/linkage decision unanswered, private authenticated reviewer and Android browser delivery unavailable, supervised configuration not injected. Any schemas/ACL/config/deploy/real Google consent require their own gates. Prepared approval PG tests and earlier PG evidence are separate; this candidate does not activate them or claim end-to-end operation.

### Final broad accounting (no exclusions)
Reran all50 selected integration-related modules after making already-installed psycopg importable: **710 tests =707 successful,2 failures,1 error,0 skips**. This is a broader selection, still not the entire repository test suite. Exact modules and failing test IDs: HOST_CURRENT_COMPOSITION_BROAD_RESULTS_20261023.json. The693-pass selection excludes all17 tests in three baseline-failing modules (14 of those17 do pass); it must not be presented as a green global suite.

Exact inherited failing tests:
- test_meta_private_db_check.PrivateDatabasePreflightTests.test_readonly_valid_connect_uses_no_database_writes
- test_meta_test_reply_claim.MetaDurableReplyTests.test_valid_receipt_claimed_in_database_before_transport
- test_family_pilot_pg.FamilyPilotParserTests.test_fake_sender_does_not_trigger_external_call

To reproduce broad selection, use the same command above but load modules from HOST_CURRENT_COMPOSITION_BROAD_RESULTS_20261023.json; expect710 and the listed failures, not a green assertion.

Baseline reproduction (exact original tree, no overlay):
```
cd /workspace/scratch/bc65923f56f2/operator_host_baseline_verification/nexus_integrado
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_family_pilot_pg test_meta_private_db_check test_meta_test_reply_claim -q
```
Result:17 tests,2 failures/1 error with the same test IDs. No source edits to resolve these unrelated inherited failures were made.
