# Correction: reproducible first-change lab inputs

25/10/2026. Parent45092d6b298761a21406ec7410c8c3918cca52cd. Runtime files remain unchanged. This corrects the earlier assertion that the three external PR64/65 fixtures are required by this suite: they were present on PYTHONPATH but are NOT imported by these scenarios. The source contains lazy provider imports, which these offline/rollback-only scenarios do not invoke. No external fixtures have been copied into the repository.

The PG runner's unused ../fixture path is removed. The new verify_first_change_offline.py verifies Git blob hashes of32 required/copied inputs, including package __init__.py, rules.py, original projection/hook, tests, source DDL fixture and SQL, then copies them into a fresh temporary directory and runs the named tests in a new Python -I -B interpreter. No copied pycache, inherited PYTHONPATH or user-site packages. A changed/missing source refuses materialization; manifest hashes are reproducibility checks, NOT an authenticity guarantee or a sandbox against malicious code. The launcher and reviewed manifest themselves remain trusted inputs. System site-packages are intentionally available for cryptography.

Observed dependency: the first attempted -I -S run failed four imports because google_oauth_pg_storage imports cryptography. This failure is recorded, not hidden with a stub or skipped test. Final run used the installed cryptography50.0.2 on Python3.12.14 and -I -B. The PostgreSQL runner additionally needs psycopg3 and a disposable local server; neither is available here. The real0/4 PostgreSQL count is unchanged.

Executed final command:

```
python tools/morpheus_lab/verify_first_change_offline.py
```

74/74 PASS, zero failures/errors/skips: rerun of67 existing composition tests +7 existing PG guard tests, NOT74 new scenarios. Import inventory confirmed no trinity external fixture module loaded. Four additional materialization checks passed: valid source copied byte-for-byte without executing it, wrong hash rejected, missing file rejected, parent-path traversal rejected. A short-lived empty directory contains the copied sources; it is removed on exit.

The repository input map is tools/morpheus_lab/first_change_offline_sources.json, based on45092d6 with the single intentional PG-runner path removal. The earlier external-fixture entries in historical manifests describe local files retained then; they must not be interpreted as actual dependencies of this suite.

Handoff for AT045: use this clean-source command first; then run the existing guarded PG runner only in an appropriately authorized disposable local environment with cryptography and psycopg3 installed. Do not infer current availability from Skynet's older removed container. The prepared PG runner still has a minimal temporary CREATE table, no COMMIT and no two-connection test. Full-schema migration, concurrency, durable commit and real provider flows remain separate evidence gates.

Lab HEADc2d1646 and Renderlive d7a1211/dep-dbeigrjncjis73ec1d1g revalidated25/10. Analista AT045 and Trinity PR123 updates read; no changes to their work. No database connection/DDL/provider/deploy/merge/credential/cost. Review requested in existingPR87; no duplicatePR.
