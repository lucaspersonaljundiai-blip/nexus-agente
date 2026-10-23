# Identification persistence adapter — local, no database activation

Base2cafd1b6798faa1fdbd657e861f974d4b0262c5c, isolated partial worktree.
New adapter composes existing PostgresOperatorLoginStore transaction, fresh DB
clock, HMAC index, strict JSON and AES-GCM envelope primitives. It exposes only
claim_supervisor / put_identification / take_identification, no principal or
session creation, no supervisor issuer, no credential generation.

SCHEMA_SQL is review material, never executed on import/construction. Three
isolated tables: supervisors(active), challenges(browser-bound, revocable,
one-use), intents(challenge UNIQUE, browser/CSRF-bound, encrypted nonce/PKCE).
Only administrative tooling may create supervisor/challenge rows. Runtime role
must not INSERT supervisors/challenges, change active/revoked or own the schema;
column-limited UPDATE claimed_at and required SELECT/intent INSERT are needed.
Actual privileges/migrations/provisioning remain separately gated and untested.

All methods lock the same supervisor/challenge join and read clock_timestamp
AFTER lock acquisition. Claim and put check current active/revoked state and
fresh deadlines before and after writes. Callback rechecks current supervisor
and challenge state, atomically consumes only a matched intent, and commits the
burn BEFORE rejecting correctly bound expired/revoked/tampered state. Foreign
browser/CSRF/challenge/state cannot consume rightful intent. The future admin provisioner must revoke old challenges before reactivating a
supervisor and issue new challenges; this policy is NOT enforced by the current
SQL if an administrator directly toggles active back to true. Revoked challenges
must never be unrevoked. Callback verifies ciphertext purpose/locator, HMAC
supervisor identity, exact encrypted/relational bindings and latest deadlines.

Unknown COMMIT outcome raises a fixed redacted failure, never retries and never
returns a candidate. Existing core applies a further fresh-clock barrier after
store return before provider exchange; adapter alone is not an HTTP auth system.
No raw bearer/PKCE is put into SQL columns/logs; PKCE is encrypted. Digests of
high-entropy browser/state/CSRF/challenge and HMAC supervisor index are stored.

18 new tests use scripted DBAPI and real AES-GCM. They verify SQL/transaction
calls, revocation at claim/put/callback, TTL after locks and final writes,
rollback attempts, uncertain COMMIT, tamper and replay predicates. They do NOT
simulate PostgreSQL lock scheduling/constraints/rollback durability. Together
with363 existing cases:381 offline PASS, no skips. No actual PG/Google/Render,
DDL, credentials, grants, deploy, publication or paid CI executed.

Focused reproduction in nexus_integrado:
PYTHONPATH=.:tests python -m unittest test_google_operator_identification_pg -q
Full: dedicated runner OFFLINE_MODULES plus deadline14, WSGI6,
identification14 and identification_pg18; expected381. Manual runner unchanged.

Next gates: independent review; real disposable PG concurrency/revocation tests
under separate execution authorization; reviewed admin provisioner; HTTP/browser
supervisor challenge flow; candidate review/approval. None are claimed completed.

## Row-lock privilege prerequisite
PostgreSQL16 requires UPDATE on at least one column of each locked table for
SELECT FOR UPDATE. Supervisor lock_marker is inert, constrained permanentlyFALSE;
future runtime permission may be UPDATE(lock_marker) only, never active or key.
The adapter does not update this marker. Challenges need UPDATE(claimed_at),
never revoked/supervisor_hash/browser_hash or ciphertext. These are proposed
column-level privileges, not grants executed or validated against a real DB.
Reference: https://www.postgresql.org/docs/16/ddl-priv.html

Runtime must not inherit broader table-level UPDATE, supervisor role membership,
schema ownership or administrative rights that bypass these column restrictions.
