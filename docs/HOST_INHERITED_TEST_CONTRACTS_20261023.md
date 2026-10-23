# Three inherited test contracts — local correction only

Base58e952d324a9f50bd8d27a7a8ad5da4cb46c162f, isolated operator_host_contract_tests branch test/skynet-current-host-contract-regressions-local-20261023. Only three test files and this document change. No application/host/configuration/credentials changes. Issue46 checked22:09UTC: Morpheus reservations concern booking journal/outbox, not these tests; no external lock reservation claimed.

## Classification grounded in source history
- family_pilot_send_once: commit bb26d004981289bf92a3aca05787d59cd6cfadbc explicitly restricted responses to opted-in PAI role. The old malformed-sender fixture omitted the role and therefore failed earlier with PermissionError, not ValueError. Fixture now supplies that role solely to reach sender validation; a separate negative case verifies absent/wrong/case-mismatched roles cannot reach mocked DB or transport. No actual authorization or message is created.
- meta_config_startup_audit: bf4aba4ee2f7e3f6b8cbe92575829efc06f174f2 added aggregate delivery-status reads. The old test incorrectly assumed to_regclass was the final statement and had no iterable fetchall fixture. Tests now verify exact read-only transaction/timeout prefixes, aggregate query scoped by parameterized clinic, resulting counters and no delivery proof/secret reflection. Missing inbox avoids aggregates; aggregate failure cannot report status success.
- meta_test_reply_once:30dc010b334f055b520fe5c87fdbe3fd1a8056ca changed one-shot to a global approved-operation claim per clinic, not one claim per inbound receipt. Tests now assert the fixed operation ID, equality with inserted claim key, absence of raw inbound receipt and stable claim identity across two distinct inbound fixtures. Existing no-receipt/ON-CONFLICT duplicate denial and no-commit assertions remain intact.

No assertions were weakened to permit real side effects. These are test-fixture/expected-contract corrections, not business-rule changes.

## Before and after
Before editing: three modules17tests,2failures+1error, identical to original c2d1646 and reviewed58e952d evidence.
After editing:21focused PASS/0skip. Four additional regression cases account for the increase.
Same complete selection of50integration-related modules previously710tests now714tests PASS,0failures/errors/skips, no exclusions. This is NOT the whole repository suite or provider/PG/E2E proof.

Reproduce from nexus_integrado:
```
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_family_pilot_pg test_meta_private_db_check test_meta_test_reply_claim -q
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python - <<'PY'
import json,sys,unittest
sys.path.append('/workspace/scratch/bc65923f56f2/pg-local-lab/venv/lib/python3.12/site-packages')
m=json.load(open('../docs/HOST_CURRENT_COMPOSITION_BROAD_RESULTS_20261023.json'))['modules']
r=unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromNames(m))
assert r.testsRun==714 and r.wasSuccessful() and not r.skipped
PY
```
The appended existing local psycopg package is for mocked receipt tests only, not a database connection. No installation, PG execution, external provider, deployment, remote write or cost. Prior HOST_CURRENT_COMPOSITION reports describe their original snapshot and remain historical; this document records the corrected test snapshot.
