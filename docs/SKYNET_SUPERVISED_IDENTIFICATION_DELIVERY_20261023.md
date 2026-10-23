# Supervised identification delivery — review only

Remote parent: 846b824b4c21ab909b8491c7ef562c3a10893fa6 (PR66).
Full remote base tree: 1a7c4289cf550cca11ec4283c4597e940fc7808c.
Reviewed local candidate: 37a11d5aacae9db9f54c7b6930f04e5046e724ab.
Local ancestry is synthetic/partial; only the paths below are overlaid on the COMPLETE remote tree.

## Scope and evidence
423 offline tests PASS, zero skips, independently reproduced. New identification HTTP and private PostgreSQL candidate intake are disabled/unmounted until explicitly composed. Candidate is NOT a session, administrator, approval or Google Calendar grant.

Includes Morpheus deadline patch19dde2d + reviewed WSGI response-boundary composition35d053f, identification core2cafd1b, PG adapterea4ecf3, prepared real testsfa63490, HTTP6e7a8ef and intake37a11d5. Morpheus host module is included as source dependency for reviewed tests; existing meta_webhook_wsgi entrypoint is NOT changed or connected to it on this branch.

Candidate constructor now requires server-produced challenge_digest; mixed-version consumers are incompatible. Runtime never accepts this field as a browser identity/approval. Two ceremonies of the same supervisor cannot exchange candidates.

Nine PostgreSQL identification tests are PREPARED, not run. They do not cover the new candidate table. Offline DBAPI/concurrency fixtures are not real SQL/ACL/locks/durability evidence. PR70 separately reports329offline+12PG for846b824; those results do not validate these new modules.

Manual workflows and runner remain untouched. Existing manual runner selects329offline+12PG and DOES NOT claim coverage of the new423 suite. Do not dispatch it as evidence for this delivery. No automatic workflow trigger was found; Render auto-deploy/previews are off and target another branch. No Actions/deploy/merge/OAuth activation is part of this publication.

## Reproduce local offline suite
From nexus_integrado with existing pinned OAuth test dependencies:

```python
import os
from scripts import run_operator_login_pg_lab as r
extra = ('test_morpheus_oauth_callback_deadline', 'test_morpheus_published_oauth_deadline', 'test_published_oauth_wsgi_boundary', 'test_google_operator_identification', 'test_google_operator_identification_pg', 'test_google_operator_identification_pg_real_guard', 'test_google_operator_identification_http', 'test_google_operator_candidate_pg')
p = r.execute_tests(dict(os.environ), r.OFFLINE_MODULES + extra, 423)
print(p.stdout)
print(p.stderr)
raise SystemExit(p.returncode)
```

Run with PYTHONPATH=.:tests. No real PG module is selected. No secrets needed.

## Gates remaining
Reviewed supervisor challenge/browser delivery, private review and separate one-use approval provisioning; real PG schema/least-privilege tests including intake; trusted HTTPS/proxy/logging; runtime composition and explicit deployment/Google consent permissions. No public supervisor issuer or automatic first-arrival ownership exists.

## Exact code/document overlay blobs
- docs/IDENTIFICATION_REAL_PG_PREPARED_20261023.md: 4a74fcf03e7e1523831876933f938ca0979bae19
- docs/MORPHEUS_PUBLISHED_OAUTH_DEADLINE_20261023.md: aa13495da470ff708e4ca5f85950521fc63263fd
- docs/OPERATOR_CANDIDATE_INTAKE_LOCAL_20261023.md: 78ee1b4e827fa83c2d5bbe8736fdecaa46e68448
- docs/OPERATOR_IDENTIFICATION_HTTP_LOCAL_20261023.md: 69c0331eeb6b8e00efa44f2dbf1b3af02b89c40a
- docs/OPERATOR_IDENTIFICATION_LOCAL_20261023.md: af71854a7c3894aeae516acf03644b9913d697da
- docs/OPERATOR_IDENTIFICATION_PG_LOCAL_20261023.md: c8e0deaff2a83477c5ad14489c9ed1c098696c24
- docs/SKYNET_MORPHEUS_OAUTH_COMPOSITION_20261023.md: b15cba7859c006e97ccfdc6dedfadc598aec8eb1
- nexus_integrado/nexus_adaptacao/google_integration_runtime.py: 6962e7d366605e69d6037573d6b1546374bfe3af
- nexus_integrado/nexus_adaptacao/google_oauth_backend_http.py: 5a4dbb345be80683523166378dfe4d42e3693cb3
- nexus_integrado/nexus_adaptacao/google_operator_candidate_pg.py: f3a67b2fff86e044cdd1f668ca753bb814d5b902
- nexus_integrado/nexus_adaptacao/google_operator_identification.py: f94455752f3e43a58c1a66554d4f559a47126d48
- nexus_integrado/nexus_adaptacao/google_operator_identification_http.py: 9489ee8ad41d41956767b566b2c09893f27d6069
- nexus_integrado/nexus_adaptacao/google_operator_identification_pg.py: d0b35ff0775ba49cf2334cf864dedb5dd6656c8c
- nexus_integrado/tests/test_google_operator_candidate_pg.py: 7c7c4a2f0e07dc8c3c23ba2055f505f82e5a73d6
- nexus_integrado/tests/test_google_operator_identification.py: f07ac55edcbcd66eb85af7328d2282f4d9fb9e97
- nexus_integrado/tests/test_google_operator_identification_http.py: 1e2da26fcc7674cac4cb2b8088bc3a0158a705cd
- nexus_integrado/tests/test_google_operator_identification_pg.py: d0d8c74d7c6fed9e5b81a62144b57a05b9b49fa9
- nexus_integrado/tests/test_google_operator_identification_pg_real.py: aaca797ac93ca60b504467faf7d9ab998e786145
- nexus_integrado/tests/test_google_operator_identification_pg_real_guard.py: a3e1f88cf9a58f8378f7e19504479ae55a196712
- nexus_integrado/tests/test_morpheus_oauth_callback_deadline.py: 70f26e860ff60d35f71d14bae0a059265bf871b4
- nexus_integrado/tests/test_morpheus_published_oauth_deadline.py: 8f72e3d6ed06f86b28ac5bdce4daa7db932118fd
- nexus_integrado/tests/test_published_oauth_wsgi_boundary.py: 01c7d3a4f394ac59a2f4373c6ba5884d3d34f879

All other remote blobs are preserved unchanged. No local venv, __pycache__, partial-tree metadata, credentials or clinical data included.
