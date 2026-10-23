# Independent private bootstrap loader validation

Tested source: `5bbe10413b490eed51c0a416401860cabf94a262`.
Execution: 2026-10-23 22:41:37–22:42:44 UTC (19:41:37–19:42:44 Brasília).

11 PostgreSQL tests passed in 26.037 seconds. 30 offline adapter/guard tests passed in 0.279 seconds. Zero failures/errors/skips. This is the extended eleven-case suite, not twenty distinct cases when added to the prior nine.

## Evidence and integrity

- [Console](evidence/work-private-loader-pg-20261023.log), SHA256 `805825e44268ef074e57847c63a29878ea90b2948bf294d8dadb5d4e1b0d9685`.
- [VM result](evidence/work-private-loader-pg-20261023.json).
- [159-source Git blob manifest](../tools/work_private_loader_pg_sources_20261023.json), SHA256 `59ac1cf85ffbfd8e8d6962139a9bd9e19b0ccd346f633afe43c269c8f0779447`.
- [Exact local executor](../tools/build_work_private_loader_pg_vm_20261023.py).

159 host source files and 159 corresponding guest copies were hash-checked against the pinned source tree, including after execution. Production modules, prepared tests and guards were unchanged.

## Reproduction

Reuse the existing local PR70 VM assets, with Python 3.12, PostgreSQL 16.15, psycopg 3.3.6 and its cryptography dependencies. The published builder requires those pre-existing package/dependency directories; it does not download them. Supply a fresh output directory. Resolve the pinned manifest paths from the tested commit before running:

```sh
python tools/build_work_private_loader_pg_vm_20261023.py \
  --base-guest /path/to/prepared-minimal-guest \
  --package-root /path/to/extracted-ubuntu-packages \
  --source-root /path/to/pinned-source \
  --source-manifest tools/work_private_loader_pg_sources_20261023.json \
  --dependencies /path/to/prepared-python-dependencies \
  --output /path/to/fresh-output --run
```

Guest command: `PYTHONPATH=.:tests python -m unittest test_google_operator_approval_pg_real -v`, with the four original opt-ins and lab root documented in the pinned Skynet instructions. The builder runs the original five guards plus 25 offline adapter tests before enabling real-PG opt-ins. It requires exact counts and rejects skips.

QEMU/TCG guest: no NIC, host ports or shared directories; private Unix socket; OS uid1000. PostgreSQL restricted runtime role and temporary NOLOGIN reviewer use the original fixtures. Cleanup independently queried the catalogs: zero target schemas/reviewer roles remained; PostgreSQL stopped and VM exited 0.

## Limits

Proves the supplied tests on the pinned snapshot, including loader references/revocation and deadline following an observed lock. Does not prove minimum operational ACLs in Render, authenticated administrative channel, Android pairing, live first-admin approval, Google consent, Calendar writes, WhatsApp or E2E. RAM guest is not a crash recovery test. No deploy, external provider, real credential, message, event, cloud change or paid CI was used.

Original checkpoint: issue #46 comment 6376197748. These files preserve the runnable test record; they do not change the application's implementation.
